"""Deterministic, Context-only reference selection; never a query identity ranker."""
from __future__ import annotations

import hashlib
from pathlib import Path

from rdkit import Chem, DataStructs, rdBase
from rdkit.Chem import rdFingerprintGenerator, rdMolDescriptors, Descriptors

from .features import canonical_hash

IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
POLICY = {"version":"context-representatives-v1", "fingerprint":"Morgan", "radius":2,
          "bits":2048, "chirality":False, "centrality_anchor_limit":256,
          "quality_order":["inside_fixed_grid", "associated_protons_available", "all_carbon_types_known"],
          "first":"maximum mean Tanimoto within highest coverage tier",
          "rest":"maximum minimum Tanimoto distance within highest remaining coverage tier",
          "deduplicate":"canonical non-isomeric graph", "tie_break":"sample_id then graph hash"}
POLICY_ID = canonical_hash({**POLICY,"implementation_sha256":IMPLEMENTATION_SHA,"rdkit":rdBase.rdkitVersion})


def molecular_summary(molecule):
    return {"formula":rdMolDescriptors.CalcMolFormula(molecule),
            "exact_mass_da":float(Descriptors.ExactMolWt(molecule)),
            "heavy_atoms":molecule.GetNumHeavyAtoms(),"property_source":"computed from reference structure; RDKit "+rdBase.rdkitVersion}


def coverage(record):
    carbon, proton = record.get("carbon_rows",[]),record.get("proton_rows",[])
    outside=sum(not 0<=float(row[1])<230 for row in carbon)+sum(not 0<=float(row[0])<14 for row in proton)
    known=sum(row[2] in (0,1,2,3) for row in carbon)
    values={"carbon_resonances":len(carbon),"associated_protons":len(proton),
            "known_carbon_types":known,"outside_fixed_grid":outside}
    # This orders observed modality availability, not experimental reliability.
    return (outside==0,bool(proton),known==len(carbon)), values


def select_representatives(records, limit=6):
    if not 1<=limit<=24:
        raise ValueError("代表结构数量应为1至24")
    if any(r.get("role")!="context" for r in records):
        raise ValueError("代表候选只能来自Context，不能读取校准、评估或Query")
    generator=rdFingerprintGenerator.GetMorganGenerator(radius=2,fpSize=2048,includeChirality=False)
    groups, excluded = {}, []
    for record in records:
        smiles=record.get("canonical_smiles") or record.get("canonical_isomeric_smiles")
        molecule=Chem.MolFromSmiles(smiles or "")
        if molecule is None or not molecule.GetNumAtoms() or not record.get("carbon_rows"):
            excluded.append(record["sample_id"])
            continue
        graph=Chem.MolToSmiles(molecule,isomericSmiles=False)
        tier, availability=coverage(record)
        item={"record":record,"molecule":molecule,"graph":graph,"tier":tier,"availability":availability,
              "tie":(record["sample_id"],canonical_hash(graph)),"fp":generator.GetFingerprint(molecule)}
        old=groups.get(graph)
        if old is None or tier>old["tier"] or tier==old["tier"] and item["tie"]<old["tie"]:
            groups[graph]=item
    candidates=sorted(groups.values(),key=lambda x:x["tie"])
    tier=max((x["tier"] for x in candidates),default=None)
    top=[x for x in candidates if x["tier"]==tier]
    anchors=sorted(top,key=lambda x:canonical_hash(x["graph"]))[:POLICY["centrality_anchor_limit"]]
    anchor_fps=[x["fp"] for x in anchors]
    for item in top:
        item["centrality"]=sum(DataStructs.BulkTanimotoSimilarity(item["fp"],anchor_fps))/len(anchors)
    selected=[]
    if top:
        selected.append(min(top,key=lambda x:(-x["centrality"],x["tie"])))
    remaining=[x for x in candidates if x not in selected]
    while remaining and len(selected)<limit:
        best_tier=max(x["tier"] for x in remaining)
        pool=[x for x in remaining if x["tier"]==best_tier]
        for item in pool:
            item["distance"]=1-max(DataStructs.BulkTanimotoSimilarity(item["fp"],[x["fp"] for x in selected]))
        chosen=min(pool,key=lambda x:(-x["distance"],x["tie"]))
        selected.append(chosen)
        remaining.remove(chosen)
    audit={"policy_id":POLICY_ID,"policy":POLICY,"rdkit":rdBase.rdkitVersion,"implementation_sha256":IMPLEMENTATION_SHA,
           "eligible_context_rows":len(records),"usable_structure_groups":len(candidates),
           "excluded_rows":len(excluded),"excluded_sample_ids":sorted(excluded),
           "candidate_membership_hash":canonical_hash(sorted([[r["sample_id"],r.get("canonical_smiles") or r.get("canonical_isomeric_smiles")] for r in records])),
           "candidate_content_hash":canonical_hash(sorted([[r["sample_id"],r.get("canonical_smiles") or r.get("canonical_isomeric_smiles"),r["carbon_rows"],r["proton_rows"]] for r in records])),
           "centrality_mode":"exact" if len(top)<=len(anchors) else "deterministic_anchor_estimate",
           "centrality_anchor_count":len(anchors),"centrality_anchor_hash":canonical_hash([x["graph"] for x in anchors]),
           "selected_sample_ids":[x["record"]["sample_id"] for x in selected]}
    values=[]
    for index,item in enumerate(selected):
        reason="coverage_then_medoid" if index==0 else "coverage_then_diversity"
        description=("在当前模态覆盖优先组中，类内平均结构相似性最高" if audit["centrality_mode"]=="exact" else "在当前模态覆盖优先组中，对固定代表锚点的平均结构相似性最高") if index==0 else "在剩余模态覆盖优先组中，与已选代表的最小结构距离最大"
        if len(candidates)==1:description="当前唯一合格结构组"
        values.append({**item["record"],"molecular_properties":molecular_summary(item["molecule"]),
                       "representative":{"rank":index+1,"reason_code":reason,"reason":description,
                                         "availability":item["availability"],"selection":audit}})
    return values
