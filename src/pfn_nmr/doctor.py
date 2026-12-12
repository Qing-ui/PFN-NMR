"""Lightweight local launch diagnostics; imports no model or chemistry runtime."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
from pathlib import Path
from .inference_device import TORCH_VERSION, supported_torch

REQUIRED={'numpy':None,'torch':TORCH_VERSION,'tabpfn':'8.0.8','scikit-learn':None,'duckdb':'1.2.2','rdkit':'2026.9.1'}


def inspect(root):
    root=Path(root).resolve()
    packages={}
    issues=[]
    for name,expected in REQUIRED.items():
        try:version=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:version=None
        packages[name]=version
        if version is None:issues.append(f'缺少{name}')
        elif expected and not (supported_torch(version) if name=='torch' else version==expected):
            issues.append(f'{name}需要{expected}，当前{version}')
    for relative in ['configs/features/historical_2662.json','web/index.html','web/app.js','web/style.css','web/vendor/openchemlib.js']:
        if not (root/relative).is_file():issues.append('缺少源码资源：'+relative)
    return {'runtime_ready':not issues,'python':platform.python_version(),'packages':packages,'issues':issues,
            'workspace':str(root),'catalog_exists':(root/'storage/local/catalog.sqlite').is_file(),
            'note':'缺参考数据或模型权重可以先启动工作台导入与定义任务；预测前另做权重及兼容性校验。'}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    result=inspect(args.root)
    if args.json:print(json.dumps(result,ensure_ascii=False))
    elif result['runtime_ready']:print('本机运行依赖已就绪。'+result['note'])
    else:
        print('启动前需要处理：'+'；'.join(result['issues']))
        print('在项目虚拟环境运行 python -m pip install -e ".[desktop]"，并确认当前目录包含完整源码。')
    raise SystemExit(0 if result['runtime_ready'] else 2)


if __name__=='__main__':main()
