"""Immutable taxonomy and row buckets over the shared COCONUT catalog."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import random
import re
import sqlite3
import zlib

from .coconut_store import CoconutCatalog, VARIANT_BITS, readonly
from .context_policy import allocate_rows
from .features import canonical_hash

VERSION = "coconut-taxonomy-v1"
SPACE = "coconut_taxonomy"
ROLES = {"context": "train", "calibration": "validation", "evaluation": "test"}
SHIKIMATES = "Shikimates and Phenylpropanoids"
REMAINDER = "OTHER"
MISSING = {"", "nan", "na", "n/a", "none", "null", "unknown"}
LIGNAN_CLASSES = {
    "Neolignans", "Arylnaphthalene and aryltetralin lignans", "Furofuranoid lignans",
    "Dibenzocyclooctadienes lignans", "Furanoid lignans", "Dibenzylbutyrolactone lignans",
    "Dibenzylbutane lignans", "Minor lignans",
}
ZH = {
    "Alkaloids": "生物碱", "Amino acids and Peptides": "氨基酸与肽",
    "Carbohydrates": "碳水化合物", "Fatty acids": "脂肪酸", "Polyketides": "聚酮",
    SHIKIMATES: "莽草酸与苯丙烷类", "Terpenoids": "萜类",
    "Coumarins": "香豆素", "Flavonoids": "黄酮类", "Isoflavonoids": "异黄酮类",
    "Lignans": "木脂素（COCONUT）", "Neolignans": "新木脂素",
    "Monoterpenoids": "单萜", "Sesquiterpenoids": "倍半萜",
    "Diterpenoids": "二萜", "Triterpenoids": "三萜", "Steroids": "甾体",
    "Cembrane diterpenoids": "西松烷型二萜",
    "Colensane and Clerodane diterpenoids": "Colensane 与克罗烷型二萜",
    "Kaurane and Phyllocladane diterpenoids": "贝壳杉烷与扁枝杉烷型二萜",
    "Labdane diterpenoids": "半日花烷型二萜",
    "Iridoids monoterpenoids": "环烯醚萜",
}
FAMILIES = (
    ((SHIKIMATES, "Coumarins"), "Coumarins", "香豆素"),
    (("Terpenoids", "Monoterpenoids"), "Monoterpenoids", "单萜"),
    ((SHIKIMATES, "@flavonoids"), "Flavonoids and isoflavonoids", "广义黄酮"),
    (("Terpenoids", "Sesquiterpenoids"), "Sesquiterpenoids", "倍半萜"),
    ((SHIKIMATES, "@lignans"), "Lignans and neolignans", "广义木脂素"),
    (("Terpenoids", "Diterpenoids"), "Diterpenoids", "二萜"),
    (("Terpenoids", "Triterpenoids"), "Triterpenoids", "三萜"),
    (("Alkaloids",), "Alkaloids", "生物碱"),
)


def directory(catalog):
    return catalog.root / "prepared" / VERSION


def clean(value):
    value = (value or "").strip()
    return value if value.casefold() not in MISSING else ""


def path_of(fields):
    path = []
    for field in map(clean, fields):
        if not field:
            break
        path.append(field)
    return tuple(path)


def key_of(path):
    return "np:" + canonical_hash(list(path))[:24]


def normalized(value):
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def build_nodes(paths, frozen):
    nodes = {}
    members = defaultdict(list)
    for signature, path in enumerate(paths):
        memberships = [path[:i] for i in range(1, len(path) + 1)]
        if path[:2] in {(SHIKIMATES, "Flavonoids"), (SHIKIMATES, "Isoflavonoids")}:
            memberships.append((SHIKIMATES, "@flavonoids"))
        if path[:2] == (SHIKIMATES, "Lignans") and (len(path) == 2 or path[2] in LIGNAN_CLASSES):
            memberships.append((SHIKIMATES, "@lignans"))
        for membership in memberships:
            members[membership].append(signature)
    custom = {path: (en, zh) for path, en, zh in FAMILIES if path[-1].startswith("@")}
    for path in sorted(members):
        en, zh = custom.get(path, (path[-1], ZH.get(path[-1], path[-1])))
        node_id = key_of(path)
        nodes[node_id] = dict(id=node_id, parent=key_of(path[:-1]) if len(path)>1 else "",
                              en=en, zh=zh, depth=len(path), signatures=members[path],
                              path=list(path), curated=path in custom)
    native_fine = defaultdict(list)
    for node in nodes.values():
        if node["depth"] == 3:
            native_fine[normalized(" ".join(node["path"]))].append(node["id"])
    broad = {label: key_of((label,)) for label in frozen["broad"]["classes"] if label != REMAINDER}
    match = {}
    for label in frozen["fine"]["classes"]:
        if label == REMAINDER:
            continue
        options = native_fine[normalized(label)]
        if len(options) != 1:
            raise ValueError(f"Frozen fine path mapping is ambiguous or missing: {label} -> {options}")
        match[label] = options[0]
    presets = {"broad": broad, "fine": match, "families": {key_of(p):key_of(p) for p, _, _ in FAMILIES}}
    if any(node not in nodes for preset in presets.values() for node in preset.values()):
        raise ValueError("Missing native taxonomy pathway or family")
    return nodes, presets


def _publish(catalog, root, frozen):
    source = catalog.root / "catalog.sqlite"
    index = root / "index.sqlite"
    with closing(sqlite3.connect(index)) as db, readonly(source) as src:
        db.executescript("""
            DROP TABLE IF EXISTS tax_members; DROP TABLE IF EXISTS buckets;
            CREATE TABLE buckets(id INTEGER PRIMARY KEY, signature INTEGER, role TEXT,
                                 mask INTEGER, rows INTEGER, groups BLOB);
            CREATE INDEX bucket_signature ON buckets(signature,role,mask);
            CREATE TABLE tax_members(bucket INTEGER,position INTEGER,row_id INTEGER,group_no INTEGER,
                                    PRIMARY KEY(bucket,position)) WITHOUT ROWID;
            CREATE INDEX tax_member_row ON tax_members(bucket,row_id);
            CREATE TEMP TABLE stage(signature INTEGER, role TEXT, mask INTEGER,
                                    row_id INTEGER PRIMARY KEY, group_no INTEGER);
        """)
        keys = sorted({path_of(r) for r in src.execute(
            "SELECT DISTINCT np_pathway,np_superclass,np_class FROM compounds")}-{()})
        signatures = {path: i for i,path in enumerate(keys)}
        nodes, presets = build_nodes(keys, frozen)
        groups = {}
        counts = defaultdict(int)

        def source_rows():
            for row_id, pathway, sup, fine, mask, role, group in src.execute("""
                SELECT c.row_id,c.np_pathway,c.np_superclass,c.np_class,c.default_mask,r.role,r.group_id
                FROM compounds c CROSS JOIN roles r ON r.row_id=c.row_id AND r.split_version='structure_v1'
                ORDER BY c.row_id
            """):
                path = path_of((pathway,sup,fine))
                if not path:
                    continue
                signature = signatures[path]
                counts[signature] += 1
                if mask:
                    yield signature,role,mask,row_id,groups.setdefault(group,len(groups))

        db.executemany("INSERT INTO stage VALUES (?,?,?,?,?)", source_rows())
        # A rare class may have only held-out spectra in the inherited split.
        # Anchor a whole group in this revision when a usable modality has no
        # train member, keeping all rows in that group together across tasks.
        anchors = set()
        for bits in set(VARIANT_BITS.values()):
            anchors.update(row[0] for row in db.execute("""
                SELECT MIN(group_no) FROM stage WHERE (mask & ?)=?
                GROUP BY signature HAVING SUM(role='train')=0
            """, (bits,bits)))
        db.execute("CREATE TEMP TABLE anchors(id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO anchors VALUES (?)", ((g,) for g in anchors))
        db.execute("UPDATE stage SET role='train' WHERE group_no IN (SELECT id FROM anchors)")
        width = (len(groups)+7)//8
        rollup = defaultdict(lambda: dict.fromkeys(VARIANT_BITS,0))
        current = None
        bucket = 0
        rows = []
        group_bits = bytearray(width)

        def write_bucket():
            signature,role,mask = current
            db.execute("INSERT INTO buckets VALUES (?,?,?,?,?,?)",
                       (bucket,signature,role,mask,len(rows),zlib.compress(group_bits,1)))
            db.executemany("INSERT INTO tax_members VALUES (?,?,?,?)",
                           ((bucket,i,row_id,group) for i,(row_id,group) in enumerate(rows)))
            if role == "train":
                for variant,bits in VARIANT_BITS.items():
                    if mask & bits == bits:
                        rollup[signature][variant] += len(rows)

        for signature,role,mask,row_id,group in db.execute(
                "SELECT * FROM stage ORDER BY signature,role,mask,row_id"):
            key = (signature,role,mask)
            if key != current:
                if current is not None:
                    write_bucket()
                bucket += 1
                current = key
                rows = []
                group_bits = bytearray(width)
            rows.append((row_id,group))
            group_bits[group//8] |= 1 << (group%8)
        if current is not None:
            write_bucket()
        db.execute("ANALYZE")
        db.commit()
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Taxonomy index integrity check failed")
    for node in nodes.values():
        node["records"] = sum(counts[s] for s in node["signatures"])
        node["eligible"] = {v:sum(rollup[s][v] for s in node["signatures"]) for v in VARIANT_BITS}
    binding = dict(corpus_revision=catalog.revision, split_version="taxonomy_structure_v1",
                   rare_context_groups=len(anchors), vocabulary_hash=canonical_hash(nodes),
                   frozen_hash=canonical_hash(presets))
    return dict(format=VERSION, status="ready", binding=binding,
                revision=canonical_hash(binding), nodes=nodes, presets=presets)


def prepare(catalog, project):
    from .coconut_build import BuildLease
    root = directory(catalog)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    with BuildLease(root):
        if path.is_file():
            return manifest(root, catalog.revision)
        frozen = json.loads((Path(project)/"configs/libraries/historical_taxonomy8_63.json").read_text("utf-8"))
        result = _publish(catalog, root, frozen)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
        tmp.replace(path)
        return result


@lru_cache(maxsize=4)
def manifest(root, corpus_revision):
    data = json.loads((Path(root)/"manifest.json").read_text("utf-8"))
    if data["format"] != VERSION or data["status"] != "ready" or data["binding"]["corpus_revision"] != corpus_revision:
        raise ValueError("COCONUT 分类索引版本不匹配")
    return data


def tree(catalog):
    root = directory(catalog)
    if not (root/"manifest.json").is_file():
        return None
    data = manifest(root,catalog.revision)
    return {"nodes":[{k:v for k,v in n.items() if k!="signatures"} for n in data["nodes"].values()],
            "presets":{k:list(p.values()) for k,p in data["presets"].items()},
            "revision":data["revision"]}


def browse_path(catalog, node_id):
    node = manifest(directory(catalog), catalog.revision)['nodes'].get(node_id)
    if node is None:
        raise ValueError('未知的 COCONUT 分类')
    path = node['path']
    # The pathway comparison uses the existing (pathway, row_id) index.
    predicates, params = ['c.np_pathway=?'], [path[0]]
    if len(path) < 2:
        return predicates, params
    if path[1] == '@flavonoids':
        predicates.append("TRIM(c.np_superclass) IN ('Flavonoids','Isoflavonoids')")
    elif path[1] == '@lignans':
        missing, classes = sorted(MISSING), sorted(LIGNAN_CLASSES)
        marks = lambda values: ','.join('?' for _ in values)
        predicates.append("TRIM(c.np_superclass)='Lignans'")
        predicates.append(f"(LOWER(TRIM(COALESCE(c.np_class,''))) IN ({marks(missing)}) OR TRIM(c.np_class) IN ({marks(classes)}))")
        params.extend([*missing, *classes])
    else:
        predicates.append('TRIM(c.np_superclass)=?')
        params.append(path[1])
        if len(path) == 3:
            predicates.append('TRIM(c.np_class)=?')
            params.append(path[2])
    return predicates, params


def compiled(data, targets, domain, include_other):
    """Most specific selected descendant wins. Resolve equal-level overlapping
    curated/native nodes in favor of the explicit curated family."""
    nodes = data["nodes"]
    if not targets or len(targets)>584 or len(set(targets.values())) != len(targets) or not set(targets.values()) <= nodes.keys():
        raise ValueError("请选择不同的分类，单次最多 584 类")
    allowed = set(nodes[domain]["signatures"]) if domain else {
        signature for n in nodes.values() if n["depth"]==1 for signature in n["signatures"]}
    if domain and any(not allowed.intersection(nodes[node]["signatures"]) for node in targets.values()):
        raise ValueError("所选类别和比较范围没有交集")
    by_output = {label: [] for label in targets}
    for label,node in sorted(targets.items(),key=lambda kv:(nodes[kv[1]]["depth"],nodes[kv[1]]["curated"]),reverse=True):
        signatures = sorted(allowed.intersection(nodes[node]["signatures"]))
        by_output[label] = signatures
        allowed.difference_update(signatures)
    if include_other:
        # A remainder is the unselected known classes at the requested
        # resolution. Fine defaults leave missing fine annotations unknown.
        threshold = min(nodes[node]["depth"] for node in targets.values())
        known = {s for n in nodes.values() if n["depth"]>=threshold for s in n["signatures"]}
        if remaining := sorted(allowed.intersection(known)):
            by_output[REMAINDER] = remaining
    if len(by_output) < 2 or len(by_output)>584:
        raise ValueError("请选择至少两类，或为一个目标加入有参考的其余类别")
    return by_output


def support(db, by_output, variant, *, include_incidence=False):
    bits = VARIANT_BITS[variant]
    rows = {target: defaultdict(int) for target in by_output}
    masks = {target: defaultdict(int) for target in by_output}
    for target,signatures in by_output.items():
        for r in buckets(db,signatures,bits,incidence=True):
            rows[target][r["role"]] += r["rows"]
            masks[target][r["role"]] |= int.from_bytes(zlib.decompress(r["groups"]),"little")
    if include_incidence:
        return masks
    return [(target,role,n,masks[target][role].bit_count())
            for target,counts in rows.items() for role,n in counts.items()]


def buckets(db, signatures, bits, role=None, incidence=False):
    if not signatures:
        return []
    fields = "id,role,rows,groups" if incidence else "id,role,rows"
    frames = ",".join("?" for _ in signatures)
    extra,params = (" AND role=?",(*signatures,bits,bits,role)) if role else ("",(*signatures,bits,bits))
    return db.execute(
        f"SELECT {fields} FROM buckets WHERE signature IN ({frames}) AND (mask & ?)=?{extra} ORDER BY id", params
    ).fetchall()


def sample(db, frames, quota, rng):
    total = sum(frame["rows"] for frame in frames)
    if quota == total:
        for frame in frames:
            yield from db.execute("SELECT row_id,group_no FROM tax_members WHERE bucket=?",(frame["id"],))
        return
    selected = iter(sorted(rng.sample(range(total),quota)))
    index = next(selected,None)
    offset = 0
    for frame in frames:
        boundary = offset+frame["rows"]
        local = []
        while index is not None and index < boundary:
            local.append(index-offset)
            index = next(selected,None)
        for start in range(0,len(local),500):
            part = local[start:start+500]
            slots = ",".join("?" for _ in part)
            yield from db.execute(f"SELECT row_id,group_no FROM tax_members WHERE bucket=? AND position IN ({slots})",
                                  (frame["id"],*part))
        if index is None:
            break
        offset = boundary


def selected(specification, role, limit, binding):
    from .comparison_index import REMAINDER as COMPARED_REMAINDER
    targets = specification["targets"]
    projection = specification.get("projection")
    groups = projection["groups"] if projection else {t:[t] for t in targets}
    mapped = binding["taxonomy_members"]
    if COMPARED_REMAINDER in targets and not projection:
        raise ValueError("缺少其余类别定义")
    bits = VARIANT_BITS[binding["variant"]]
    seed = int(canonical_hash([binding["index_revision"],binding["variant"],targets,groups,role])[:13],16)
    with readonly(Path(binding["index_root"])/"index.sqlite") as db:
        frames = {t:buckets(db,sorted({s for label in groups[t] for s in mapped[label]}),bits,ROLES[role]) for t in targets}
        available = {t:sum(f["rows"] for f in frames[t]) for t in targets}
        allocation = allocate_rows(available,limit) if role=="context" else None
        records = []
        rng = random.Random(seed)
        for t in targets:
            quota = allocation["counts"][t] if allocation else available[t]
            records.extend({"row_number":row,"group_id":f"np-group-{group}","class_id":t,"role":role}
                           for row,group in sample(db,frames[t],quota,rng))
    return records,available,allocation,seed


def register(store,catalog,data,by_output,variant):
    from .corpus_tasks import REVERSE_ROLE
    root = directory(catalog)
    binding = dict(catalog_root=str(catalog.root),index_root=str(root),index_revision=data["revision"],
                   corpus_revision=catalog.revision,base_protocol_hash=catalog.manifest["protocol_hash"],
                   space=SPACE,scope="",variant=variant,taxonomy_members=by_output,index_stamp=store._file_stamp(root/"index.sqlite"))
    descriptor = dict(owner="local",snapshot=catalog.revision,entity="molecule",
                      schema_hash=binding["base_protocol_hash"],corpus_task_binding=binding,
                      index_hash=canonical_hash(binding),provenance=dict(base_protocol_hash=binding["base_protocol_hash"],
                      source_kind="predicted",corpus_task_binding=binding))
    block_id = canonical_hash(descriptor)
    classes = list(by_output)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM blocks WHERE block_id=?",(block_id,)).fetchone():
            with readonly(root/"index.sqlite") as source:
                stats = support(source,by_output,variant)
            db.execute("INSERT OR IGNORE INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (block_id,"local",catalog.revision,binding["base_protocol_hash"],"molecule","external-corpus",
                        catalog.revision,sum(s[2] for s in stats),2662,json.dumps(descriptor,ensure_ascii=False)))
            db.executemany("INSERT OR IGNORE INTO vocabulary VALUES (?,?,?)",
                           ((block_id,i,label) for i,label in enumerate(classes)))
            codes = {label:i for i,label in enumerate(classes)}
            db.executemany("INSERT OR IGNORE INTO target_support VALUES (?,?,?,?,?)",
                           ((block_id,codes[label],REVERSE_ROLE[role],n,g) for label,role,n,g in stats))
    return block_id,store.create_subset(owner="local",block_id=block_id,targets=classes)


def entry(app,catalog,definition):
    data = manifest(directory(catalog),catalog.revision)
    preset = definition.get("preset")
    targets = data["presets"][preset] if preset else dict.fromkeys(definition["nodes"])
    if not preset:
        targets = {k:k for k in targets}
    domain = definition.get("domain","")
    if domain and domain not in data["nodes"]:
        raise ValueError("未知的比较范围")
    by_output = compiled(data,targets,domain,definition.get("other",False))
    family = "broad" if preset=="broad" else "fine"
    identity = canonical_hash([data["revision"],definition])
    blocks = {}
    tasks = {}
    for variant in VARIANT_BITS:
        blocks[variant],tasks[variant] = register(app.store,catalog,data,by_output,variant)
    labels = {k:{lang:data["nodes"][v][lang] for lang in ("zh","en")} for k,v in targets.items()}
    if REMAINDER in by_output:
        labels[REMAINDER] = {"zh":"其余类别","en":"Other categories"}
    info = dict(space=SPACE,family=family,revision=data["revision"],scope=definition.get("domain",""),
                corpus_revision=catalog.revision,blocks=blocks,taxonomy_definition=definition,
                taxonomy_nodes=targets,taxonomy_other=REMAINDER in by_output)
    title = {"broad":"天然产物大类","fine":"天然产物细类","families":"八个常用家族"}.get(preset,"自选分类")
    return family+"_corpus_taxonomy_"+identity[:16],dict(
        classes=list(by_output), title=title, entity="molecule", target_kind="single_label", source_kind="predicted",
        class_labels=labels, block_id=blocks["full"], task_id=tasks["full"], preflight=app.store.preflight("local",tasks["full"]),
        corpus_task=info,registry_revision=identity,reference_profile=dict(profile_kind="corpus_indexed_v1",space=family))


def installed(app,catalog):
    if not (directory(catalog)/"manifest.json").is_file():
        return {}
    definitions = [{"preset":"broad","other":True},{"preset":"fine","other":True},{"preset":"families"}]
    path = app.store.root/"corpus-taxonomy-tasks.json"
    if path.is_file():
        definitions.extend(json.loads(path.read_text("utf-8")))
    return dict(entry(app,catalog,body) for body in definitions)


def create(app, body):
    if not isinstance(body,dict) or set(body)!={"nodes","other","domain"} or not isinstance(body["nodes"],list) or any(
            not isinstance(i,str) for i in body["nodes"]) or len(set(body["nodes"]))!=len(body["nodes"]) or type(
            body["other"]) is not bool or not isinstance(body["domain"],str):
        raise ValueError("分类选择设置无效")
    catalog = app.corpus.catalog()
    case,value = entry(app,catalog,body)
    with app.lock:
        from .service import atomic_json
        path = app.store.root/"corpus-taxonomy-tasks.json"
        values = json.loads(path.read_text("utf-8")) if path.is_file() else []
        if body not in values:
            atomic_json(path,[*values,body])
        app.catalog[case] = value
    return {"case":case}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog",required=True)
    parser.add_argument("--project",required=True)
    args = parser.parse_args()
    catalog = CoconutCatalog(args.catalog)
    try:
        result = prepare(catalog,args.project)
        print(json.dumps(dict(revision=result["revision"],nodes=len(result["nodes"]),binding=result["binding"])))
    finally:
        catalog.close()


if __name__ == "__main__":
    main()
