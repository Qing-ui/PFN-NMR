"""Versioned user targets and explicit SMARTS/structure matching, separate from X."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from rdkit import Chem, rdBase
from rdkit.Chem.Draw import rdMolDraw2D

from .features import canonical_hash
from . import scaffolds
from . import fragment_index

MATCHER_IMPLEMENTATION_SHA = canonical_hash({'chemistry':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    'scaffolds':scaffolds.IMPLEMENTATION_SHA})

BUILTINS = [
    ("carbonyl", "羰基", "[CX3]=[OX1]"),
    ("hydroxyl", "羟基", "[OX2H]"),
    ("benzene", "苯环", "c1ccccc1"),
    ("ester", "酯键", "[CX3](=[OX1])[OX2][#6]"),
    ("amine", "非酰胺胺", "[NX3;H2,H1;!$(NC=O)]"),
    ("ether", "醚键", "[#6][OX2][#6]"),
]


def source_from_definition(definition):
    matching=definition.get('matching','substructure_presence')
    if matching not in ('substructure_presence',scaffolds.MATCHING):raise ValueError('目标匹配方式不支持')
    if matching==scaffolds.MATCHING and (definition.get('use_chirality',False) or definition.get('allow_disconnected',False)):
        raise ValueError('精确骨架规则固定忽略立体且要求单个连通结构，不能同时启用其他匹配设置')
    kind, expression = definition.get("format", "smarts"), definition.get("expression", "")
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 20000:
        raise ValueError("请输入有效的SMARTS、SMILES或MOL结构")
    if matching==scaffolds.MATCHING and kind=='smarts':raise ValueError('精确骨架需输入SMILES或MOL分子结构，不能使用SMARTS查询')
    if kind == "smarts":
        query = Chem.MolFromSmarts(expression)
    elif kind == "smiles":
        query = Chem.MolFromSmiles(expression)
    elif kind == "mol":
        query = Chem.MolFromMolBlock(expression, sanitize=True, removeHs=True, strictParsing=True)
    else:
        raise ValueError("目标格式只能为smarts、smiles或mol")
    if matching==scaffolds.MATCHING and query is not None and query.GetNumAtoms()>512:
        raise ValueError('用于提取骨架的输入结构超过512个原子的本地上限')
    if query is None or not 1 <= query.GetNumAtoms() <= (512 if matching==scaffolds.MATCHING else 64):
        raise ValueError("目标无法解析，或超出64个原子的本地规则上限")
    if len(Chem.GetMolFrags(query)) != 1 and definition.get("allow_disconnected") is not True:
        raise ValueError("检测到不连通片段；请明确启用同时要求所有片段，或分条加入多个目标")
    if kind=="smarts" and definition.get("use_chirality") and "$(" in expression and any(c in expression for c in ("@","/","\\")):
        raise ValueError("递归SMARTS内部的立体约束尚未验证，请改用显式原子／键的立体表达")
    return query


def query_from_definition(definition):
    if definition.get('matching')==fragment_index.MATCHING:return fragment_index.validate_definition(definition)
    query=source_from_definition(definition)
    if definition.get('matching')==scaffolds.MATCHING:
        core,contract,_=scaffolds.target(query)
        if 'scaffold' in definition and definition['scaffold']!=contract:
            raise ValueError('精确骨架规范结构或政策与原输入不一致')
        return core
    if 'scaffold' in definition:raise ValueError('子结构规则不能携带精确骨架契约')
    return query


def normalize_target(value):
    if isinstance(value,dict) and value.get('matching')==fragment_index.MATCHING:
        raise ValueError('冻结412片段只能通过已验证的词表准备，不能作为普通SMARTS导入或改写')
    if not isinstance(value,dict) or not isinstance(value.get('use_chirality',False),bool) or not isinstance(value.get('allow_disconnected',False),bool):
        raise ValueError('目标定义及立体匹配设置无效')
    query=query_from_definition(value)
    expression=value['expression'] if value.get('format')=='mol' else value['expression'].strip()
    definition={'format':value.get('format','smarts'),'expression':expression,
        'alias':str(value.get('alias',''))[:100],'use_chirality':value.get('use_chirality',False),
        'allow_disconnected':value.get('allow_disconnected',False),'canonical_smarts':Chem.MolToSmarts(query),
        'matching':value.get('matching','substructure_presence'),'source':str(value.get('source','user-defined'))[:200],
        'rdkit':rdBase.rdkitVersion}
    if definition['matching']==scaffolds.MATCHING:
        definition['scaffold']=scaffolds.target(source_from_definition(value))[1]
    return definition


def rule_identity(definition):
    result={'canonical_smarts':definition['canonical_smarts'],'use_chirality':definition['use_chirality'],
        'matching':definition['matching']}
    if definition['matching']==scaffolds.MATCHING:result.update(scaffold=definition['scaffold'],rdkit=definition['rdkit'])
    return result


def matches(molecule, definition):
    if definition.get("rdkit",rdBase.rdkitVersion)!=rdBase.rdkitVersion:
        raise ValueError("目标规则的RDKit版本不同，请新建规则版本并重新编译")
    query = query_from_definition(definition)
    if definition.get('matching')==fragment_index.MATCHING:
        from .fragment_rules import ring_systems,ring_safe,graph_key
        source_indices=[a.GetIdx() for a in molecule.GetAtoms() if a.GetAtomicNum()!=1]
        rw=Chem.RWMol(molecule)
        for i in range(molecule.GetNumAtoms()-1,-1,-1):
            if molecule.GetAtomWithIdx(i).GetAtomicNum()==1:rw.RemoveAtom(i)
        heavy=rw.GetMol();heavy.UpdatePropertyCache(strict=False);systems=ring_systems(heavy)
        candidates=heavy.GetSubstructMatches(query,uniquify=True,useChirality=False,maxMatches=10001);result=[]
        for values in candidates[:10000]:
            if not ring_safe(values,systems) or graph_key(heavy,values)!=definition['fragment']['graph_key']:continue
            atoms={source_indices[i] for i in values}
            bonds=[b.GetIdx() for b in molecule.GetBonds() if b.GetBeginAtomIdx() in atoms and b.GetEndAtomIdx() in atoms]
            result.append({'atom_ids':sorted(atoms),'bond_ids':bonds})
        return {'known':bool(result) or len(candidates)<=10000,'matches':result,'truncated':len(candidates)>10000}
    if definition.get('matching')==scaffolds.MATCHING:
        return scaffolds.evidence(scaffolds.extract(molecule),scaffolds.target(query)[1])
    values = molecule.GetSubstructMatches(query, uniquify=True, useChirality=definition["use_chirality"], maxMatches=1001)
    result = []
    for atoms in values[:1000]:
        bonds = [molecule.GetBondBetweenAtoms(atoms[b.GetBeginAtomIdx()], atoms[b.GetEndAtomIdx()]).GetIdx() for b in query.GetBonds()]
        result.append({"atom_ids": list(atoms), "bond_ids": bonds})
    known=True
    if not values and definition["use_chirality"]:
        centers=[a.GetIdx() for a in query.GetAtoms() if a.GetChiralTag()!=Chem.ChiralType.CHI_UNSPECIFIED]
        stereo_bonds=[b for b in query.GetBonds() if b.GetStereo() not in (Chem.BondStereo.STEREONONE,Chem.BondStereo.STEREOANY)]
        candidates=molecule.GetSubstructMatches(query,uniquify=True,useChirality=False,maxMatches=1001)
        if len(candidates)>1000:
            known=False
        for candidate in candidates[:1000]:
            unassigned=any(molecule.GetAtomWithIdx(candidate[i]).GetChiralTag()==Chem.ChiralType.CHI_UNSPECIFIED for i in centers)
            unassigned|=any(molecule.GetBondBetweenAtoms(candidate[b.GetBeginAtomIdx()],candidate[b.GetEndAtomIdx()]).GetStereo() in (Chem.BondStereo.STEREONONE,Chem.BondStereo.STEREOANY) for b in stereo_bonds)
            if unassigned:
                known=False
                break
    return {"matches": result, "truncated": len(values) > 1000,"known":known}


def display_graph(molecule, occurrence=None):
    """Suppress display hydrogens while remapping source-indexed highlights."""
    view = Chem.Mol(molecule)
    for atom in view.GetAtoms():atom.SetIntProp('_pfn_display_source', atom.GetIdx())
    for bond in view.GetBonds():bond.SetIntProp('_pfn_display_source', bond.GetIdx())
    view = Chem.RemoveHs(view)
    if occurrence is None:return view, None
    atoms=set(occurrence.get('atom_ids', []));bonds=set(occurrence.get('bond_ids', []))
    return view, {'atom_ids':[a.GetIdx() for a in view.GetAtoms() if a.GetIntProp('_pfn_display_source') in atoms],
                  'bond_ids':[b.GetIdx() for b in view.GetBonds() if b.GetIntProp('_pfn_display_source') in bonds]}


def draw(molecule, occurrence=None, width=480, height=300):
    drawer = rdMolDraw2D.MolDraw2DSVG(width, height)
    options = drawer.drawOptions()
    options.padding, options.bondLineWidth, options.clearBackground = .1, 1.8, False
    for atom in molecule.GetAtoms():
        if atom.HasQuery() and atom.GetAtomicNum()>0:
            symbol=Chem.GetPeriodicTable().GetElementSymbol(atom.GetAtomicNum())
            hydrogens=atom.GetNumExplicitHs()
            charge=atom.GetFormalCharge()
            options.atomLabels[atom.GetIdx()]=symbol+("H"+(str(hydrogens) if hydrogens>1 else "") if hydrogens else "")+("+" if charge==1 else "-" if charge==-1 else str(abs(charge))+("+" if charge>0 else "-") if charge else "")
    atoms, bonds = (occurrence or {}).get("atom_ids", []), (occurrence or {}).get("bond_ids", [])
    color = (.96, .78, .36)
    drawer.DrawMolecule(molecule, highlightAtoms=atoms, highlightBonds=bonds,
        highlightAtomColors={i:color for i in atoms}, highlightBondColors={i:color for i in bonds})
    drawer.FinishDrawing()
    return drawer.GetDrawingText()


def frozen_definition(db,revision):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='frozen_fragment_rules'").fetchone():return None
    row=db.execute('SELECT definition_json FROM frozen_fragment_rules WHERE revision=?',(revision,)).fetchone()
    if not row:return None
    value=json.loads(row[0])
    from .fragment_index import validate_definition
    validate_definition(value)
    if value['revision']!=revision:raise ValueError('冻结片段规则版本不一致')
    return value


class TargetLibrary:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS target_revisions (
                revision TEXT PRIMARY KEY, entry_id TEXT NOT NULL, owner TEXT NOT NULL,
                definition_json TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS target_visibility (
                owner TEXT NOT NULL, revision TEXT NOT NULL REFERENCES target_revisions(revision),
                visible INTEGER NOT NULL, PRIMARY KEY(owner,revision)
              );
            """)
        for key, alias, expression in BUILTINS:
            self.save("builtin", {"format":"smarts", "expression":expression, "alias":alias,
                "use_chirality":False, "source":"PFN-NMR curated SMARTS v1", "entry_id":"builtin."+key})
        for key,alias,expression in scaffolds.BUILTINS:
            self.save('builtin',{'format':'smiles','expression':expression,'alias':alias,'matching':scaffolds.MATCHING,
                'source':'PFN-NMR example RDKit Murcko scaffolds v1; not historical584','entry_id':'builtin.scaffold.'+key})

    def save(self, owner, value):
        definition=normalize_target(value)
        identity={'owner':owner,**rule_identity(definition)}
        entry_id = value.get("entry_id") if owner == "builtin" else "user."+canonical_hash(identity)[:14]
        revision = canonical_hash({"entry_id":entry_id,"owner":owner,**definition})
        with self.store.connect() as db:
            if owner!="builtin":
                db.execute("INSERT OR REPLACE INTO target_visibility SELECT ?,revision,0 FROM target_revisions WHERE entry_id=? AND owner=?",(owner,entry_id,owner))
            db.execute("INSERT OR IGNORE INTO target_revisions VALUES (?,?,?,?)",(revision,entry_id,owner,json.dumps(definition,ensure_ascii=False)))
            db.execute("INSERT OR REPLACE INTO target_visibility VALUES (?,?,1)",(owner,revision))
        return self.get(owner,revision)

    def get(self, owner, revision):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM target_revisions WHERE revision=? AND owner IN (?, 'builtin')",(revision,owner)).fetchone()
            frozen=frozen_definition(db,revision) if row is None else None
        if frozen:return frozen
        if row is None:
            raise PermissionError("目标不存在或无权访问")
        definition=json.loads(row['definition_json'])
        if canonical_hash({'entry_id':row['entry_id'],'owner':row['owner'],**definition})!=row['revision']:
            raise ValueError('目标规则版本校验失败，不能使用已改变的定义')
        return {"id":row["entry_id"], "revision":row["revision"], "owner":row["owner"], **definition}

    def list(self, owner, include_hidden=False):
        with self.store.connect() as db:
            rows = db.execute("""SELECT r.revision,COALESCE(v.visible,1) AS visible FROM target_revisions r
                LEFT JOIN target_visibility v ON r.revision=v.revision AND v.owner=?
                WHERE r.owner IN (?, 'builtin') AND (r.owner!='builtin' OR r.rowid=(SELECT MAX(newer.rowid) FROM target_revisions newer WHERE newer.entry_id=r.entry_id AND newer.owner='builtin'))
                ORDER BY r.owner,r.entry_id""",(owner,owner)).fetchall()
        return [{**self.get(owner,r["revision"]),"visible":bool(r["visible"])} for r in rows if include_hidden or r["visible"]]

    def visibility(self, owner, revision, visible):
        self.get(owner,revision)
        if not isinstance(visible,bool):
            raise ValueError("visible应为布尔值")
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO target_visibility VALUES (?,?,?)",(owner,revision,int(visible)))
        return {"revision":revision,"visible":visible}
