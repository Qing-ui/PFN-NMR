"""Bounded, process-local prepared Context sessions. Query data never keys a fit."""
from __future__ import annotations

import gc
import hashlib
import os
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from .features import canonical_hash
from .model import TabPFN3Session, ADAPTER_IMPLEMENTATION_SHA

IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def current_memory_bytes():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
                'PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage',
                'QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
        current=ctypes.windll.kernel32.GetCurrentProcess
        current.restype=wintypes.HANDLE
        query=ctypes.windll.psapi.GetProcessMemoryInfo
        query.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
        query.restype=wintypes.BOOL
        counters=Counters();counters.cb=ctypes.sizeof(counters)
        if not query(current(),ctypes.byref(counters),counters.cb):raise ctypes.WinError()
        return int(counters.WorkingSetSize)
    return int(Path('/proc/self/statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE')


class PreparedSessions:
    def __init__(self, *, capacity=2, factory=TabPFN3Session):
        if type(capacity) is not int or not 0 <= capacity <= 4:raise ValueError('Context cache capacity must be 0–4')
        self.capacity,self.factory=capacity,factory
        self.device=None
        self.entries=OrderedDict()
        self.events=[]

    def begin_job(self):
        self.events=[]

    def clear(self):
        self.entries.clear();gc.collect()

    def acquire(self, *, owner, namespace, checkpoint, context, protocol, variant='full', threads=2,
                estimators=1, class_strategy='native', code_rows=8, progress=None, model_binding=None, verified_checkpoint=None):
        if not isinstance(owner,str) or not owner or not isinstance(namespace,str) or not namespace:
            raise ValueError('Prepared sessions require explicit owner and task identity')
        started=time.perf_counter()
        path=Path(checkpoint).resolve();stat=path.stat()
        arrays={}
        for name in ('X','y'):
            value=np.ascontiguousarray(context[name])
            arrays[name]={'dtype':value.dtype.str,'shape':list(value.shape),'sha256':hashlib.sha256(value.tobytes()).hexdigest()}
        binding={'owner':owner,'namespace':namespace,'arrays':arrays,'classes':context['classes'],
            'sample_ids':list(map(str,context['sample_ids'])),'groups':list(map(str,context.get('groups',[]))),
            'schema_hash':context['schema_hash'],'base_protocol_hash':context['base_protocol_hash'],
            'protocol':canonical_hash(protocol),'variant':variant,'threads':threads,'estimators':estimators,
            'class_strategy':class_strategy,'code_rows':code_rows,'checkpoint':str(path),
            'checkpoint_stamp':[stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns],
            'adapter_sha256':ADAPTER_IMPLEMENTATION_SHA,'cache_sha256':IMPLEMENTATION_SHA}
        if self.device is not None:
            binding['device']=self.device.device
        key=canonical_hash(binding)
        if model_binding:
            binding['model_binding']=model_binding;key=canonical_hash(binding)
        # The pinned ManyClass wrapper refits code rows inside predict_proba.
        # Retaining that wrapper would not reuse those fits; keep its validated path.
        eligible=self.capacity>0 and len(context['classes'])<=160
        if eligible and key in self.entries:
            session=self.entries.pop(key);self.entries[key]=session;session.progress=progress
            if isinstance(session,TabPFN3Session):
                import torch
                torch.set_num_threads(session.threads)
                os.environ['TABPFN_ALLOW_CPU_LARGE_DATASET']='1' if session.model_manifest['allow_cpu_large_dataset'] else '0'
            event={'status':'reused_context','binding':key,'prepare_seconds':0.,'lookup_seconds':time.perf_counter()-started}
        else:
            if not eligible:self.clear()
            while self.entries and len(self.entries)>=self.capacity:
                self.entries.popitem(last=False);gc.collect()
            options={'model_binding':model_binding} if model_binding else {}
            if verified_checkpoint:options['verified_checkpoint']=verified_checkpoint
            if self.device is not None:options['device']=self.device
            session=self.factory(checkpoint=path,threads=threads,estimators=estimators,class_strategy=class_strategy,code_rows=code_rows,progress=progress,**options)
            session.prepare(context=context,protocol=protocol,variant=variant)
            if eligible:self.entries[key]=session
            event={'status':'prepared' if eligible else 'not_cached_manyclass' if len(context['classes'])>160 else 'cache_disabled',
                'binding':key,'prepare_seconds':session.prepare_seconds_excluding_imports,'lookup_seconds':time.perf_counter()-started}
        self.events.append(event)
        return session,event

    def report(self):
        return {'context_entries':len(self.entries),'context_capacity':self.capacity,'events':[dict(e) for e in self.events],
            'cache_implementation_sha256':IMPLEMENTATION_SHA}
