"""Prepare ReCQC 2.0 assignments from the catalog's exact default observations."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import zlib

import numpy as np
from rdkit import Chem

from .coconut_build import BuildLease
from .coconut_store import CoconutCatalog, VARIANT_BITS, readonly
from .features import canonical_hash
from .recqc20_scoring import AssignedSpectrum,CarbonAssignment

FORMAT = 'pfn-corpus-recqc20-v2'


def directory(catalog):
    return catalog.root/'prepared/recqc20_v2'


def project(graph,properties,carbon,proton):
    molecule = Chem.Mol(zlib.decompress(graph))
    carbons = {atom.GetIdx():atom for atom in molecule.GetAtoms() if atom.GetAtomicNum()==6}
    if set(carbons)!={int(row[0]) for row in carbon} or len(carbons)!=len(carbon):
        raise ValueError('carbon_indices')
    hydrogens = {index:[] for index in carbons}
    for shift,parent in proton:
        hydrogens[int(parent)].append(float(shift))
    props = json.loads(zlib.decompress(properties))
    weight = float(props['molecular_weight'])
    if not math.isfinite(weight) or weight<=0:
        raise ValueError('formula_weight')
    rows = []
    for index,shift,kind in carbon:
        index = int(index)
        atom = carbons[index]
        attached = sum(n.GetAtomicNum()==1 for n in atom.GetNeighbors())
        if attached!=int(kind) or len(hydrogens[index])!=attached:
            raise ValueError('hydrogen_indices')
        neighbors = [n.GetIdx() for n in atom.GetNeighbors() if n.GetAtomicNum()==6]
        rows.append([index,float(shift),hydrogens[index],neighbors])
    return [weight,rows]


def prepare(catalog):
    root = directory(catalog)
    root.mkdir(parents=True,exist_ok=True)
    target = root/'manifest.json'
    binding = {'corpus_revision':catalog.revision,'variant':'default','spectrum_scope':'catalog'}
    with BuildLease(root):
        if target.is_file():
            value=json.loads(target.read_text('utf-8'))
            if value['format']!=FORMAT or value['binding']!=binding:
                raise ValueError('ReCQC 2.0 reference source changed')
            return value
        database = root/'index.sqlite'
        with closing(sqlite3.connect(database.as_uri(),uri=True)) as db, readonly(catalog.root/'catalog.sqlite') as source:
            db.executescript("""CREATE TABLE IF NOT EXISTS projections(row_id INTEGER PRIMARY KEY,payload BLOB,reason TEXT);
                CREATE TABLE IF NOT EXISTS candidates(row_id INTEGER PRIMARY KEY);""")
            if not db.execute('SELECT 1 FROM candidates LIMIT 1').fetchone():
                with db:
                    full = VARIANT_BITS['full']
                    db.executemany('INSERT INTO candidates VALUES (?)',source.execute(
                        "SELECT row_id FROM spectra WHERE variant='default' AND status='ok' AND (usable_mask & ?)=? ORDER BY row_id",(full,full)))
            after = db.execute('SELECT COALESCE(MAX(row_id),-1) FROM projections').fetchone()[0]
            while page := [r[0] for r in db.execute('SELECT row_id FROM candidates WHERE row_id>? ORDER BY row_id LIMIT 400',(after,))]:
                slots = ','.join('?' for _ in page)
                rows = source.execute(f"""SELECT c.row_id,c.graph_z,c.properties_z,s.carbon_data,s.proton_data FROM compounds c
                        CROSS JOIN spectra s ON s.row_id=c.row_id AND s.variant='default' WHERE c.row_id IN ({slots}) ORDER BY c.row_id""",page)
                with db:
                    for row,graph,properties,carbon,proton in rows:
                        try:
                            projected = project(graph,properties,np.frombuffer(carbon,dtype='<f8').reshape(-1,3),
                                                np.frombuffer(proton,dtype='<f8').reshape(-1,2))
                            db.execute('INSERT INTO projections VALUES (?,?,NULL)',(row,zlib.compress(json.dumps(projected,separators=(',',':')).encode(),1)))
                        except (ValueError,TypeError,KeyError,RuntimeError) as error:
                            db.execute('INSERT INTO projections VALUES (?,NULL,?)',(row,str(error)[:120]))
                after = page[-1]
            prepared = db.execute('SELECT COUNT(*) FROM projections WHERE payload IS NOT NULL').fetchone()[0]
            failed = db.execute('SELECT COUNT(*) FROM projections WHERE payload IS NULL').fetchone()[0]
            if prepared+failed!=db.execute('SELECT COUNT(*) FROM candidates').fetchone()[0]:
                raise ValueError('ReCQC 2.0 projection count differs')
        stat = database.stat()
        value = {'format':FORMAT,'binding':binding,'prepared':prepared,'unavailable':failed,
                 'catalog_records':catalog.manifest['records'],
                 'artifact':[stat.st_size,stat.st_mtime_ns],'revision':canonical_hash([FORMAT,binding,prepared,failed])}
        tmp = root/'manifest.tmp'
        tmp.write_text(json.dumps(value,indent=2),'utf-8')
        tmp.replace(target)
        return value


def receipt(catalog):
    root = directory(catalog)
    path = root/'manifest.json'
    if not path.is_file():
        raise ValueError('总库 ReCQC 2.0 归属索引尚未发布')
    published = json.loads(path.read_text('utf-8'))
    stat = (root/'index.sqlite').stat()
    if (published['format']!=FORMAT or published['binding']!={'corpus_revision':catalog.revision,'variant':'default','spectrum_scope':'catalog'}
        or published['artifact']!=[stat.st_size,stat.st_mtime_ns]):
        raise ValueError('总库 ReCQC 2.0 归属索引与当前参考不一致')
    return published


def load_rows(catalog,binding,target,*,identities=None):
    from .corpus_tasks import _attach_corpus,_reference_query
    published = receipt(catalog)
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        _attach_corpus(db,binding)
        db.execute('ATTACH DATABASE ? AS projection',((directory(catalog)/'index.sqlite').as_uri()+'?mode=ro',))
        if binding['space']=='skeleton584' and target!='OTHER':
            from .coconut_prepared import PreparedAnnotations
            annotations = PreparedAnnotations(catalog,'skeleton583_generated')
            db.execute('ATTACH DATABASE ? AS cores',((annotations.root/'index.sqlite').as_uri()+'?mode=ro',))
            source = (' FROM cores.vocabulary v CROSS JOIN cores.members m ON m.code=v.code'
                      ' CROSS JOIN corpus.compounds c ON c.row_id=m.row_id')
            predicate, params = 'v.label_id=?', [target]
            if binding.get('taxonomy_scope'):
                predicate += ' AND '+' AND '.join(binding['taxonomy_predicates'])
                params.extend(binding['taxonomy_parameters'])
            elif binding['scope']:
                predicate += (" AND EXISTS (SELECT 1 FROM corpus.labels l WHERE l.row_id=c.row_id"
                              " AND l.label_system='broad8' AND l.label_id=?)")
                params.append(binding['scope'])
            if identities is not None:
                predicate += ' AND c.source_id IN ('+','.join('?' for _ in identities)+')'
                params.extend(identities)
        else:
            sql,params = _reference_query({**binding,'variant':'full'},target,role=None,ids=identities)
            source, predicate = sql.split(' WHERE ',1)
        sql = ('SELECT c.row_id,c.source_id,p.payload'+source+
               ' CROSS JOIN projection.projections p ON p.row_id=c.row_id WHERE '+predicate+
               ' AND p.payload IS NOT NULL ORDER BY c.row_id')
        for row,identity,payload in db.execute(sql,params):
            weight,atoms = json.loads(zlib.decompress(payload))
            spectrum=AssignedSpectrum(identity,weight,tuple(CarbonAssignment(i,s,tuple(h),tuple(n)) for i,s,h,n in atoms))
            yield row,spectrum,canonical_hash([published['revision'],row,identity])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    args = parser.parse_args()
    catalog = CoconutCatalog(args.catalog)
    try:
        print(json.dumps(prepare(catalog),indent=2))
    finally:
        catalog.close()


if __name__=='__main__':
    main()
