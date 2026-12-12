"""Explicit offline migration/audit of one feature block; never started by HTTP."""
import argparse
import json
from pathlib import Path
from .store import LocalFeatureStore


def main():
    parser=argparse.ArgumentParser(description='离线校验一个已登记块并构建任务命中／特征行索引')
    parser.add_argument('--store',required=True)
    parser.add_argument('--owner',required=True)
    parser.add_argument('--block-id',required=True)
    parser.add_argument('--records-json',help='可选：同一块的完整已知参考JSON，仅在离线构建时读取')
    args=parser.parse_args()
    store=LocalFeatureStore(args.store)
    audit=store.verify(args.owner,args.block_id)
    if args.records_json:
        records=json.loads(Path(args.records_json).read_text(encoding='utf-8'))
        store.register_reference_records(args.owner,args.block_id,records)
    print(json.dumps({'audit':audit,
        'index':store.readiness(args.owner,args.block_id)},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
