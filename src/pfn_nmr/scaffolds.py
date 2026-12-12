"""Exact, versioned RDKit Murcko identity for known reference structures only."""
from __future__ import annotations

import hashlib
from pathlib import Path
from rdkit import Chem, rdBase
from rdkit.Chem.Scaffolds import MurckoScaffold

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MATCHING='exact_scaffold'
POLICY={'algorithm':'rdkit_murcko_v1','generic':False,'stereochemistry':'ignored',
    'atom_maps':'ignored','isotopes':'preserved','charge':'as_imported',
    'tautomers':'as_imported','target_disconnected':'reject','reference_disconnected':'unknown',
    'empty_target':'reject','empty_reference':'absent'}

BUILTINS=[('benzene','苯环骨架','c1ccccc1'),('pyridine','吡啶骨架','c1ccncc1'),
    ('naphthalene','萘骨架','c1ccc2ccccc2c1'),('indole','吲哚骨架','c1ccc2[nH]ccc2c1'),
    ('quinoline','喹啉骨架','c1ccc2ncccc2c1'),('flavone','黄酮骨架','O=c1cc(-c2ccccc2)oc2ccccc12')]


def extract(molecule):
    if molecule is None:return {'known':False,'key':None,'reason':'invalid_reference','occurrence':None}
    if len(Chem.GetMolFrags(molecule))!=1:
        return {'known':False,'key':None,'reason':'disconnected_reference','occurrence':None}
    source=Chem.Mol(molecule)
    for atom in source.GetAtoms():atom.SetAtomMapNum(atom.GetIdx()+1)
    scaffold=MurckoScaffold.GetScaffoldForMol(source)
    if not scaffold.GetNumAtoms():return {'known':True,'key':None,'reason':'acyclic','occurrence':None}
    identities=[atom.GetAtomMapNum()-1 for atom in scaffold.GetAtoms()]
    if len(set(identities))!=len(identities) or any(i<0 or i>=molecule.GetNumAtoms() for i in identities):
        raise ValueError('骨架提取未保留可靠的原子映射，不能生成标签')
    bonds=[]
    for bond in scaffold.GetBonds():
        original=molecule.GetBondBetweenAtoms(identities[bond.GetBeginAtomIdx()],identities[bond.GetEndAtomIdx()])
        if original is None:raise ValueError('骨架提取的键映射不一致，不能生成标签')
        bonds.append(original.GetIdx())
    for atom in scaffold.GetAtoms():atom.SetAtomMapNum(0)
    Chem.RemoveStereochemistry(scaffold)
    key=Chem.MolToSmiles(scaffold,canonical=True,isomericSmiles=True)
    return {'known':True,'key':key,'reason':'scaffold','occurrence':{'atom_ids':identities,'bond_ids':bonds}}


def target(molecule):
    result=extract(molecule)
    if not result['known']:raise ValueError('精确骨架目标必须是单个连通结构，不能包含盐或多个组分')
    if not result['key']:raise ValueError('无环结构没有Murcko骨架；可改用子结构存在性规则')
    core=Chem.MolFromSmiles(result['key'])
    if core is None or core.GetNumAtoms()>64:raise ValueError('精确骨架超过64个原子的本地目标上限')
    return core,{**POLICY,'canonical_smiles':result['key']},result['occurrence']


def validate_contract(contract):
    if not isinstance(contract,dict) or set(contract)!=set(POLICY)|{'canonical_smiles'} or any(contract[k]!=v for k,v in POLICY.items()):
        raise ValueError('精确骨架的算法或归一化政策不兼容，请保留原版本并核查定义')
    if not isinstance(contract['canonical_smiles'],str) or not contract['canonical_smiles']:
        raise ValueError('精确骨架缺少规范结构')


def evidence(extracted, contract):
    validate_contract(contract)
    matched=extracted['known'] and extracted['key']==contract['canonical_smiles']
    return {'matches':[extracted['occurrence']] if matched else [],'known':extracted['known'],
        'truncated':False,'reason':extracted['reason'],'matching':MATCHING}
