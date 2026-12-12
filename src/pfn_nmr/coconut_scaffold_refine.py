"""Refine C20 labels from original source graphs, reusing other prepared cores."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zlib

from rdkit import Chem,rdBase

from .coconut_build import BuildLease
from .coconut_finalize import finalize
from .coconut_scaffolds import _json
from .coconut_store import CoconutCatalog,readonly
from .features import canonical_hash
from . import historical_scaffold_rules as rules

PREDICATE="carbon_count>=18 AND (np_pathway='Terpenoids' OR LOWER(np_superclass)='diterpenoids' OR LOWER(np_class) LIKE '%diterpenoid%')"
_CORES=None
_TOPOLOGIES=None
_CARBON_SIGNATURES=None


def carbon_signature(molecule):
    """Invariant of all original C-C components; pruning never cuts a C-C bond."""
    graph=Chem.RWMol()
    mapping={}
    for atom in molecule.GetAtoms():
        if atom.GetAtomicNum()==6:
            copied=Chem.Atom(6);copied.SetNoImplicit(True)
            mapping[atom.GetIdx()]=graph.AddAtom(copied)
    for bond in molecule.GetBonds():
        a,b=bond.GetBeginAtomIdx(),bond.GetEndAtomIdx()
        if a in mapping and b in mapping:graph.AddBond(mapping[a],mapping[b],Chem.BondType.SINGLE)
    graph=graph.GetMol();graph.UpdatePropertyCache(strict=False)
    return Counter(Chem.MolFragmentToSmiles(graph,atomsToUse=list(atoms),canonical=True,
                   isomericSmiles=False,allHsExplicit=True)
                   for atoms in Chem.GetMolFrags(graph,asMols=False,sanitizeFrags=False))


def _init(definitions):
    global _CORES,_TOPOLOGIES,_CARBON_SIGNATURES
    _CORES={d['smiles']:d['code'] for d in definitions if d['family']=='diterpenoids'}
    _TOPOLOGIES=[]
    _CARBON_SIGNATURES=[]
    for key in _CORES:
        graph=Chem.MolFromSmiles(key,sanitize=False)
        _CARBON_SIGNATURES.append(carbon_signature(graph))
        query=Chem.RWMol()
        for atom in graph.GetAtoms():query.AddAtom(Chem.AtomFromSmarts('[#'+str(atom.GetAtomicNum())+']'))
        for bond in graph.GetBonds():
            query.AddBond(bond.GetBeginAtomIdx(),bond.GetEndAtomIdx(),Chem.BondType.SINGLE)
            query.ReplaceBond(query.GetNumBonds()-1,Chem.BondFromSmarts('~'))
        _TOPOLOGIES.append(query.GetMol())
    rdBase.DisableLog('rdApp.*')


def compute(row):
    row_id,graph=row
    try:
        original=Chem.Mol(zlib.decompress(graph));Chem.SanitizeMol(original)
        # Every retained carbon component stays whole: the original rules cut
        # C-hetero bonds only. Component identity ignores bond order, charge,
        # isotope, H and stereo, exactly the information normalization can alter.
        signature=carbon_signature(original)
        if not any(all(signature[key]>=count for key,count in required.items()) for required in _CARBON_SIGNATURES):
            return row_id,{'family':'diterpenoids','skeleton_smiles':None,'code':None,
                          'prefilter':'no_frozen_core_carbon_components'},None
        # Pruning only removes vertices/edges; normalization preserves elements
        # and connectivity. An accepted frozen core must therefore have this
        # element-only, any-bond topology in the original graph. Ignore charge,
        # isotope, aromaticity and stereo here so rejection is conservative.
        if not any(original.HasSubstructMatch(q,useChirality=False) for q in _TOPOLOGIES):
            return row_id,{'family':'diterpenoids','skeleton_smiles':None,'code':None,
                          'prefilter':'no_frozen_core_element_connectivity'},None
        for atom in original.GetAtoms():atom.SetIntProp('pfn_origin',atom.GetIdx())
        parent,multi,steps=rules.prune_parent(original,rules.PARENT_RULES['diterpenoids'])
        key=rules.aromatic_preserved_parent_smiles(parent)
        item={'family':'diterpenoids','skeleton_smiles':key,'used_multicut':multi,'prune_steps':steps,
              'code':_CORES.get(key),'input_representation':'original_source_graph'}
        if item['code'] is not None:
            atoms=[a.GetIntProp('pfn_origin') for a in parent.GetAtoms()]
            bonds=[original.GetBondBetweenAtoms(atoms[b.GetBeginAtomIdx()],atoms[b.GetEndAtomIdx()]).GetIdx()
                   for b in parent.GetBonds()]
            item['occurrence']={'atoms':atoms,'bonds':bonds}
        return row_id,item,None
    except (ValueError,RuntimeError) as error:
        return row_id,None,{'family':'diterpenoids','error':str(error)}


def build(catalog,*,workers=4,chunk_rows=512):
    base=catalog.root/'prepared/skeleton583_generated'
    previous=json.loads((base/'manifest.json').read_text('utf-8'))
    name='skeleton583_generated_v2'
    root=catalog.root/'prepared'/name
    root.mkdir(parents=True,exist_ok=True)
    contract={**previous['contract'],'parent_annotation_revision':previous['revision'],
              'parent_index_sha256':previous['index_sha256'],
              'builder_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'c20_input':'original_binary_source_graph_order',
              'c20_prefilter':'lossless_carbon_components_and_element_connectivity_v2',
              'c20_candidate_scope':PREDICATE,
              'c20_scope_reason':'Original C20 input is a separate structure subset. Explicit Terpenoid source pathway permits misclassified diterpenoids; initial carbon>=18 is a lossless necessary bound for the frozen C20 cores.',
              'routing':'original_family_rules_with_source_graph_c20_v2'}
    if (root/'manifest.json').is_file():
        published=json.loads((root/'manifest.json').read_text('utf-8'))
        if published['contract_hash']!=canonical_hash(contract):raise ValueError('Published refinement contract changed')
        activate(catalog,published,previous,name)
        return published
    with BuildLease(root):
        if not (root/'index.sqlite').is_file():
            temporary=root/'index.building.sqlite'
            with readonly(base/'index.sqlite') as source:
                destination=sqlite3.connect(temporary)
                source.backup(destination)
                destination.close()
            temporary.replace(root/'index.sqlite')
        db=sqlite3.connect((root/'index.sqlite').as_uri(),uri=True)
        try:
            marker=db.execute("SELECT value FROM metadata WHERE key='c20_refinement_contract'").fetchone()
            if marker and json.loads(marker[0])!=contract:raise ValueError('C20 refinement contract changed')
            db.execute('CREATE TABLE IF NOT EXISTS c20_done(row_id INTEGER PRIMARY KEY)')
            with db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES ('c20_refinement_contract',?)",(json.dumps(contract),))
                db.execute("UPDATE metadata SET value=? WHERE key='contract'",(json.dumps(contract),))
            after=db.execute('SELECT COALESCE(MAX(row_id),-1) FROM c20_done').fetchone()[0]
            done=db.execute('SELECT COUNT(*) FROM c20_done').fetchone()[0]
            with readonly(catalog.root/'catalog.sqlite') as source:
                expected=source.execute('SELECT COUNT(*) FROM compounds WHERE '+PREDICATE).fetchone()[0]
                started=time.monotonic()
                with ProcessPoolExecutor(max_workers=workers,initializer=_init,initargs=(contract['definitions'],)) as pool:
                    while True:
                        rows=source.execute('SELECT row_id,graph_z FROM compounds WHERE row_id>? AND '+PREDICATE+' ORDER BY row_id LIMIT ?',(after,chunk_rows)).fetchall()
                        if not rows:break
                        computed=list(pool.map(compute,map(tuple,rows),chunksize=16))
                        with db:
                            for row_id,item,error in computed:
                                detail=json.loads(zlib.decompress(db.execute('SELECT detail_z FROM records WHERE row_id=?',(row_id,)).fetchone()[0]))
                                detail['generated']=[r for r in detail['generated'] if r['family']!='diterpenoids']
                                detail['errors']=[r for r in detail['errors'] if r['family']!='diterpenoids']
                                if 'diterpenoids' not in detail['families']:detail['families'].append('diterpenoids')
                                db.execute("DELETE FROM members WHERE row_id=? AND code IN (SELECT code FROM vocabulary WHERE family='diterpenoids')",(row_id,))
                                if item:
                                    detail['generated'].append(item)
                                    if item['code'] is not None:
                                        db.execute('INSERT INTO members VALUES (?,?,?)',(item['code'],row_id,zlib.compress(json.dumps(item,separators=(',',':')).encode(),1)))
                                if error:detail['errors'].append(error)
                                count=db.execute('SELECT COUNT(*) FROM members WHERE row_id=?',(row_id,)).fetchone()[0]
                                status='ambiguous' if count>1 else 'matched' if count else 'error' if detail['errors'] else 'no_named_core'
                                db.execute('UPDATE records SET status=?,detail_z=? WHERE row_id=?',(status,zlib.compress(json.dumps(detail,separators=(',',':')).encode(),1),row_id))
                                db.execute('INSERT INTO c20_done VALUES (?)',(row_id,))
                        done+=len(rows);after=rows[-1][0]
                        progress={'status':'building','stage':'source_graph_c20','records':catalog.manifest['records'],
                                  'expected_records':catalog.manifest['records'],'c20_prepared':done,'c20_candidates':expected,
                                  'seconds_this_run':time.monotonic()-started}
                        _json(root/'progress.json',progress)
                        if done%5120==0:print(json.dumps(progress),flush=True)
                if done!=expected:raise ValueError('C20 candidate count differs')
        finally:db.close()
    result=finalize(catalog,name,label_system='skeleton583_generated')
    activate(catalog,result,previous,name)
    return result


def activate(catalog,result,previous,name):
    descriptor=catalog.root/'prepared/installed.json'
    installed=json.loads(descriptor.read_text('utf-8')) if descriptor.is_file() else {'format':'pfn-coconut-prepared-installation-v1','systems':{},'versions':{}}
    installed['systems']['skeleton583_generated']={'directory':name,'revision':result['revision']}
    installed['versions'][previous['revision']]='skeleton583_generated'
    installed['versions'][result['revision']]=name
    _json(descriptor,installed)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--workers',type=int,default=4)
    args=parser.parse_args()
    catalog=CoconutCatalog(args.catalog)
    result=build(catalog,workers=args.workers)
    print(json.dumps({k:v for k,v in result.items() if k!='contract'}),flush=True)
    catalog.close()


if __name__=='__main__':main()
