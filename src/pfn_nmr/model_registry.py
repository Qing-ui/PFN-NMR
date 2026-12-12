"""Read-only asset validation. Manifests never import or execute user loaders."""
from __future__ import annotations

import copy
import importlib.metadata
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .features import canonical_hash
from .inference_device import TORCH_VERSION, supported_torch
from .checkpoint_identity import EXPECTED_WEIGHT_SHA
from .store import file_hash

OFFICIAL_ID='official_tabpfn3'


def identity(path):
    stat=path.stat()
    return [stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]


class ModelRegistry:
    def __init__(self, root):
        self.root=Path(root).resolve()
        self.lock=threading.RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='pfn-asset-check')
        self.future=None
        self.models={}
        self.warnings=[]
        self.refresh()

    def resolve_checkpoint(self, relative):
        return self.resolve_checkpoint_path(self.root,relative)

    @staticmethod
    def resolve_checkpoint_path(root, relative):
        root=Path(root).resolve()
        if not isinstance(relative,str) or Path(relative).is_absolute():
            raise ValueError('权重路径必须是models/内的项目相对路径')
        path=(root/relative).resolve()
        if not path.is_relative_to(root) or not path.is_relative_to((root/'models').resolve()) or path==(root/'models').resolve():
            raise ValueError('权重路径超出项目models目录')
        return path

    def refresh(self):
        with self.lock:
            if self.future and not self.future.done():return self.snapshot()
            models={}
            warnings=[]
            for manifest_path in sorted((self.root/'configs/models').glob('*.json'))[:128]:
                try:
                    if manifest_path.stat().st_size>1024*1024:raise ValueError('模型manifest超过1 MB')
                    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
                    if not isinstance(manifest,dict):raise ValueError('模型manifest必须是对象')
                    model_id=manifest.get('model_id')
                    if not isinstance(model_id,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',model_id):raise ValueError('model_id无效')
                    if model_id in models:raise ValueError('model_id重复')
                    info={'model_id':model_id,'label':'官方 TabPFN 3.0' if model_id==OFFICIAL_ID else model_id,
                          'model_version':manifest.get('model_version'),'manifest_path':manifest_path.relative_to(self.root).as_posix(),
                          'manifest_sha256':file_hash(manifest_path),'manifest_identity':identity(manifest_path),
                          'status':'adapter_unavailable','ready':False,'reason':'该模型的加载器及任务／特征兼容性尚未验证'}
                    if model_id==OFFICIAL_ID:
                        checkpoint=manifest.get('checkpoint',{})
                        if not isinstance(checkpoint,dict):raise ValueError('checkpoint必须是对象')
                        if manifest.get('adapter')!='pfn_nmr.model.TabPFN3Session' or manifest.get('model_version')!='V3' or checkpoint.get('sha256')!=EXPECTED_WEIGHT_SHA or manifest.get('native_single_label_class_limit')!=160 or manifest.get('raw_query_encoder')!='molecular_historical_2662':
                            raise ValueError('官方V3 manifest与已验证适配器契约不同')
                        if type(checkpoint.get('byte_size')) is not int or checkpoint['byte_size']<=0:raise ValueError('权重字节数无效')
                        path=self.resolve_checkpoint(checkpoint.get('project_relative_path'))
                        info.update(checkpoint_path=checkpoint['project_relative_path'],expected_sha256=EXPECTED_WEIGHT_SHA,expected_bytes=checkpoint['byte_size'],
                                    class_limit=160,device='auto',encoder='molecular_historical_2662')
                        try:
                            from .manyclass import verify_dependencies
                            verify_dependencies()
                            info.update(manyclass_ready=True,extended_class_limit=584,manyclass_reason='固定官方扩展0.4.2及依赖源码校验通过')
                        except (ValueError,OSError,importlib.metadata.PackageNotFoundError) as error:
                            info.update(manyclass_ready=False,extended_class_limit=None,manyclass_reason=str(error))
                        mismatches=[]
                        for package,key in [('tabpfn','tabpfn_package'),('torch','torch_package')]:
                            try:actual=importlib.metadata.version(package)
                            except importlib.metadata.PackageNotFoundError:actual=None
                            expected=manifest.get(key)
                            compatible=supported_torch(actual) if package=='torch' else actual==expected
                            if expected!={'tabpfn':'8.0.8','torch':TORCH_VERSION}[package] or not compatible:
                                mismatches.append(f'{package}需要{expected}，当前{actual or "未安装"}')
                        if mismatches:info.update(status='dependency_mismatch',reason='；'.join(mismatches))
                        elif not path.is_file():info.update(status='missing_checkpoint',reason='未找到权重：'+checkpoint['project_relative_path'])
                        elif path.stat().st_size!=checkpoint['byte_size']:info.update(status='size_mismatch',reason='权重字节数与manifest不符，请核对文件')
                        else:info.update(status='checking',reason='正在本机校验权重SHA256；不加载模型、不联网',checkpoint_identity=identity(path))
                    elif manifest.get('adapter')=='tabpfn_v3_context_checkpoint_v1':
                        from .specialists import allows_manyclass, contract
                        compatibility=contract(manifest)
                        checkpoint=manifest['checkpoint']
                        if type(checkpoint.get('byte_size')) is not int or checkpoint['byte_size']<=0:raise ValueError('权重字节数无效')
                        path=self.resolve_checkpoint(checkpoint.get('project_relative_path'))
                        info.update(label=manifest.get('label',model_id),adapter=manifest['adapter'],compatibility=compatibility,
                            specialist_slot=manifest.get('specialist_slot'),provenance=manifest['provenance'],
                            deployment=manifest.get('deployment',{}),
                            checkpoint_path=checkpoint['project_relative_path'],expected_sha256=checkpoint['sha256'],expected_bytes=checkpoint['byte_size'],
                            class_limit=160,device='auto',encoder='declared_fixed_protocol',manyclass_ready=False)
                        if manifest['provenance']['kind']=='original_placeholder':info['label']=info['label']+' · 原始权重占位'
                        if allows_manyclass(compatibility):
                            from .manyclass import verify_dependencies
                            verify_dependencies();info.update(manyclass_ready=True,extended_class_limit=584)
                        versions={p:importlib.metadata.version(p) for p in ['tabpfn','torch']}
                        if versions['tabpfn']!='8.0.8' or not supported_torch(versions['torch']):
                            info.update(status='dependency_mismatch',reason='微调模型依赖版本与固定适配器不符')
                        elif not path.is_file():info.update(status='missing_checkpoint',reason='未找到权重：'+checkpoint['project_relative_path'])
                        elif path.stat().st_size!=checkpoint['byte_size']:info.update(status='size_mismatch',reason='权重字节数与manifest不符，请核对文件')
                        else:info.update(status='checking',reason='正在本机校验权重SHA256；不加载模型、不联网',checkpoint_identity=identity(path))
                    models[model_id]=info
                except (ValueError,TypeError,KeyError,OSError,importlib.metadata.PackageNotFoundError) as error:
                    warnings.append({'source':manifest_path.relative_to(self.root).as_posix(),'message':str(error)})
            if OFFICIAL_ID not in models:
                models[OFFICIAL_ID]={'model_id':OFFICIAL_ID,'label':'官方 TabPFN 3.0','status':'unregistered','ready':False,'reason':'请在configs/models登记已验证官方V3 manifest；不会自动下载权重'}
            self.models,self.warnings=models,warnings
            pending=[copy.deepcopy(m) for m in models.values() if m['status']=='checking']
            if pending:self.future=self.executor.submit(self._verify,pending)
            return self.snapshot()

    def _verify(self, pending):
        for info in pending:
            try:
                path=self.resolve_checkpoint(info['checkpoint_path'])
                digest=file_hash(path)
                stable=identity(path)==info['checkpoint_identity']
                if not stable:status,reason='changed','校验时权重发生变化，请重新检查'
                elif digest!=info['expected_sha256']:status,reason='checksum_mismatch','权重SHA256不符，请替换为manifest对应文件'
                else:status,reason='ready','本地权重与依赖契约校验通过'
            except (OSError,ValueError):status,reason='missing_checkpoint','校验时无法读取授权权重，请重新检查'
            with self.lock:
                self.models[info['model_id']].update(status=status,ready=status=='ready',reason=reason,checked_at=time.time())

    def snapshot(self):
        with self.lock:
            for model in self.models.values():
                if not model['ready']:continue
                try:
                    same=identity(self.resolve_checkpoint(model['checkpoint_path']))==model['checkpoint_identity'] and identity(self.root/model['manifest_path'])==model['manifest_identity']
                except OSError:same=False
                if not same:model.update(status='changed',ready=False,reason='文件或manifest已变化，请重新检查项目资产')
            models=[{k:v for k,v in m.items() if k not in {'manifest_identity','checkpoint_identity'}} for m in self.models.values()]
            return {'models':copy.deepcopy(models),'warnings':copy.deepcopy(self.warnings),'checking':any(m['status']=='checking' for m in models),
                    'official_ready':self.models.get(OFFICIAL_ID,{}).get('ready',False)}

    def require_ready(self, model_id=OFFICIAL_ID):
        self.snapshot()
        with self.lock:
            if model_id not in self.models:raise ValueError('所选模型尚无已验证适配器，不能自动替换成官方模型')
            info=self.models[model_id]
            if not info['ready']:raise ValueError(info['reason'])
            result={k:info[k] for k in ('model_id','model_version','manifest_path','manifest_sha256','checkpoint_path','expected_sha256','class_limit','encoder','device')}
            if model_id!=OFFICIAL_ID:result.update(adapter=info['adapter'],compatibility=info['compatibility'],weight_kind=info['provenance']['kind'])
            return result

    def resolve_binding(self, binding):
        if binding.get('model_id')==OFFICIAL_ID and binding.get('expected_sha256')!=EXPECTED_WEIGHT_SHA:
            raise ValueError('执行模型绑定不符合当前适配器')
        manifest=(self.root/binding['manifest_path']).resolve()
        if not manifest.is_relative_to((self.root/'configs/models').resolve()) or file_hash(manifest)!=binding['manifest_sha256']:
            raise ValueError('运行登记后模型manifest发生变化，请创建新运行')
        if binding.get('model_id')!=OFFICIAL_ID:
            from .specialists import contract
            value=json.loads(manifest.read_text(encoding='utf-8'));compatibility=contract(value)
            if (value['model_id']!=binding['model_id'] or value['checkpoint']['project_relative_path']!=binding['checkpoint_path'] or
                value['checkpoint']['sha256']!=binding['expected_sha256'] or compatibility!=binding.get('compatibility') or binding.get('adapter')!=value['adapter']):
                raise ValueError('微调模型绑定与登记manifest不一致')
        return self.resolve_checkpoint(binding['checkpoint_path'])

    def close(self):
        self.executor.shutdown(wait=True,cancel_futures=True)
