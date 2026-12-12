"""Pinned V3 adapter for declared precomputed columns, without NMR re-encoding."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import importlib.metadata
import os
from pathlib import Path
import time
import numpy as np
from .features import canonical_hash
from .checkpoint_identity import EXPECTED_WEIGHT_SHA
from .model import TabPFN3Session,configure_cpu_context
from .store import file_hash

IMPLEMENTATION_SHA=file_hash(Path(__file__))


@dataclass(frozen=True)
class MatrixState:
    mask:np.ndarray
    schema_hash:str
    context_ids_hash:str

    @classmethod
    def fit(cls,context,protocol):
        matrix=context['X'];ids=context['sample_ids']
        if matrix.dtype!=np.float32 or matrix.ndim!=2 or matrix.shape[1]!=protocol['features'] or not np.isfinite(matrix).all():
            raise ValueError('预计算Context矩阵与声明不一致')
        if len(ids)!=len(matrix) or len(set(ids))!=len(ids):raise ValueError('Context实体与矩阵行未对齐')
        mask=np.any(matrix!=matrix[0],axis=0)
        if not mask.any():raise ValueError('本次Context没有可用的非恒定特征列')
        if int(mask.sum())>2000:raise ValueError('本次Context有效列超过已锁定V3的2000列上限，请修改外部特征')
        mask.setflags(write=False)
        return cls(mask,canonical_hash(protocol),canonical_hash(ids))

    def transform(self,matrix):
        if matrix.ndim!=2 or matrix.shape[1]!=len(self.mask) or matrix.dtype!=np.float32 or not np.isfinite(matrix).all():
            raise ValueError('预测特征矩阵与冻结的Context列不一致')
        return np.ascontiguousarray(matrix[:,self.mask],dtype=np.float32)

    def manifest(self):
        return {'schema_hash':self.schema_hash,'context_ids_hash':self.context_ids_hash,'variant':'precomputed_all',
                'implementation_sha256':IMPLEMENTATION_SHA,'raw_columns':len(self.mask),'retained_columns':int(self.mask.sum()),
                'mask_sha256':hashlib.sha256(self.mask.tobytes()).hexdigest(),'fit_role':'context','query_refit':False}


class MatrixSession(TabPFN3Session):
    """Same locked upstream V3 / ManyClass settings; independent column adapter."""
    def prepare(self,*,context,protocol,variant='full'):
        if self.prepared:raise RuntimeError('Create a new session for a different Context')
        if variant!='full' or protocol.get('contract')!='matrix_model_input_v1' or context['base_protocol_hash']!=canonical_hash(protocol) or context['schema_hash']!=canonical_hash(protocol):
            raise ValueError('预计算特征协议、参考版本或状态不一致')
        classes=context['classes'];rows=len(context['X'])
        if not 2<=len(classes)<=584 or set(context['y'].tolist())!=set(range(len(classes))):
            raise ValueError('Context必须覆盖明确的全部输出类别')
        if len(classes)>160 and self.class_strategy!='manyclass':raise ValueError('超过160类，需要明确选择官方ManyClass')
        if rows<2 or self.threads<1 or self.estimators<1:raise ValueError('预计算模型资源参数无效')
        checkpoint_hash=file_hash(self.checkpoint)
        if checkpoint_hash!=(self.model_binding['expected_sha256'] if self.model_binding else EXPECTED_WEIGHT_SHA):raise ValueError('Checkpoint checksum mismatch')
        os.environ.update(TABPFN_DISABLE_TELEMETRY='1',HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
        configure_cpu_context(rows)
        import torch
        from tabpfn import TabPFNClassifier
        from tabpfn.constants import ModelVersion
        from tabpfn.model_loading import _load_checkpoint_cached,Checkpoint
        resolved=str(self.checkpoint.resolve())
        metadata=_load_checkpoint_cached(resolved,Checkpoint(resolved).identity())
        if metadata.get('architecture_name')!='tabpfn_v3':raise ValueError('预计算模型权重不是标准TabPFN V3架构')
        torch.set_num_threads(self.threads)
        if not getattr(torch,'_pfn_nmr_interop_set',False):torch.set_num_interop_threads(1);torch._pfn_nmr_interop_set=True
        started=time.perf_counter();self.context_rows=rows;self.state=MatrixState.fit(context,protocol)
        self.schema_hash=context['schema_hash'];self.manyclass=len(classes)>160
        self.clf=TabPFNClassifier.create_default_for_version(ModelVersion.V3,model_path=str(self.checkpoint),device=self.compute.device,
            n_estimators=self.estimators,auto_scale_n_estimators=False,random_state=20261031,n_preprocessing_jobs=1,
            fit_mode='low_memory' if self.manyclass else 'fit_preprocessors')
        limits=self.clf.get_inference_config()
        if self.state.manifest()['retained_columns']>limits.MAX_NUMBER_OF_FEATURES:raise ValueError('实际有效列超过当前模型能力')
        if not self.manyclass and len(classes)>limits.MAX_NUMBER_OF_CLASSES:raise ValueError('输出类别超过当前原生模型能力')
        extension=None
        if self.manyclass:
            from .manyclass import verify_dependencies
            from tabpfn_extensions.many_class import ManyClassClassifier
            from tabpfn_extensions.many_class._strategies import CodebookConfig,RowWeightingConfig,AggregationConfig
            extension=verify_dependencies()
            self.clf=ManyClassClassifier(self.clf,alphabet_size=160,n_estimators=self.code_rows,random_state=20261031,
                codebook_config=CodebookConfig(strategy='legacy_rest',legacy_filter_rest_train=False),row_weighting_config=RowWeightingConfig(mode='none'),
                aggregation_config=AggregationConfig(log_likelihood=True,legacy_mask_rest_log_agg=True))
        self.clf.fit(self.state.transform(context['X']),context['y'])
        if not np.array_equal(self.clf.classes_,np.arange(len(classes))):raise ValueError('模型输出列与明确词表不一致')
        self.classes=list(classes)
        self.fingerprint=canonical_hash({'protocol':protocol,'state':self.state.manifest(),'classes':classes,
            'context_x_sha256':hashlib.sha256(np.ascontiguousarray(context['X']).tobytes()).hexdigest(),'context_y':context['y'].tolist(),
            'checkpoint_sha256':checkpoint_hash,'model_binding':self.model_binding,'adapter_sha256':IMPLEMENTATION_SHA,
            'threads':self.threads,'estimators':self.estimators,'class_strategy':self.class_strategy,'code_rows':self.code_rows,
            'manyclass':extension,'seed':20261031,'device':self.compute.device,'packages':{n:importlib.metadata.version(n) for n in ('tabpfn','torch','numpy','scikit-learn')}})
        self.model_manifest={'model_version':'TabPFN-3.0','checkpoint_sha256':checkpoint_hash,'adapter_sha256':IMPLEMENTATION_SHA,
            'input_adapter':'declared_precomputed_matrix_v1','device':self.compute.device,'compute':self.compute.manifest(),
            'threads':self.threads,'estimators':self.estimators,
            'cpu_context_limit':None,'context_warning_rows':10000,'allow_cpu_large_dataset':rows>1000,'class_strategy':'manyclass' if self.manyclass else 'native',
            'manyclass':extension,'code_rows':self.code_rows if self.manyclass else None,
            'packages':{n:importlib.metadata.version(n) for n in ('tabpfn','torch','numpy','scikit-learn')}}
        if self.model_binding:self.model_manifest.update(model_id=self.model_binding['model_id'],binding=self.model_binding,
            weight_kind=self.model_binding.get('weight_kind','official_original'))
        self.prepared=True;self.prepare_seconds_excluding_imports=time.perf_counter()-started
        return self

    def predict(self,matrix,*,schema_hash):
        configure_cpu_context(self.context_rows)
        return super().predict(matrix,schema_hash=schema_hash)
