"""Pinned official ECOC wrapper with a scoped, V3-only inference optimization.

Codebook, fit, CPU/GPU preprocessing and aggregation remain upstream. Only the
Context predictions discarded by NoopRowWeighter are omitted. Adapted from the
frozen NMR benchmark's verified query-forward patch (9da9b1e8…235ce11), without
its result cache. Hooks exist only while one serial worker predicts.
"""
from __future__ import annotations

from contextlib import contextmanager
import functools
import importlib.metadata
import threading
from pathlib import Path

from .store import file_hash

IMPLEMENTATION_SHA = file_hash(Path(__file__))
SOURCE_HASHES = {
    'tabpfn/inference.py': 'b4136a2c3e19907eb91618b32e1c1ca5cf3f1f4662db333af5340915eab14541',
    'tabpfn_extensions/many_class/many_class_classifier.py': '6cec589d11c6c0cef4952681827ee4b6be8292e45ed89951b87a8e63ca6f7697',
    'tabpfn_extensions/many_class/_utils.py': '73b7fa4fdf768ee7a140cb1d1ab515b3a5ad3932b4c5b6627b34e9ebd01e689c',
    'tabpfn_extensions/many_class/_strategies.py': '44c0e12897d6a3b26820247071a3e6beda62e9d253f60a180fd0ecc15c62416c',
}
_LOCK = threading.Lock()


def verify_dependencies():
    for name, version in [('tabpfn', '8.0.8'), ('tabpfn-extensions', '0.4.2')]:
        try:actual=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:actual=None
        if actual != version:
            raise ValueError(f'ManyClass requires pinned {name}=={version}')
    for name, expected in SOURCE_HASHES.items():
        package = name.split('/')[0].replace('_', '-')
        path = Path(importlib.metadata.distribution(package).locate_file(name))
        if file_hash(path) != expected:
            raise ValueError('ManyClass dependency source checksum mismatch: ' + name)
    return {'tabpfn_extensions': '0.4.2', 'source_sha256': dict(SOURCE_HASHES),
            'implementation_sha256': IMPLEMENTATION_SHA}


@contextmanager
def prediction_scope(*, progress=None, total_rows=8, optimize=True, query_batch=128):
    """Restore every process-level hook even after a model/IO/callback failure."""
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError('Concurrent ManyClass inference in one process is unsupported')
    try:
        import numpy as np
        import torch
        import tabpfn.inference as inference
        import tabpfn_extensions.many_class.many_class_classifier as many
        from tabpfn_extensions.many_class._strategies import NoopRowWeighter
        original_row = many.run_row
        original_memory = inference.DEFAULT_SAVE_PEAK_MEMORY_FACTOR
        originals = {}
        prefix = None
        completed = 0

        @functools.wraps(original_row)
        def row(estimator, X_train, y_train_codes, X_test, **kwargs):
            nonlocal prefix, completed
            if not isinstance(kwargs['row_weighter'], NoopRowWeighter):
                raise ValueError('Only the verified NoopRowWeighter is supported')
            if prefix is not None:
                raise RuntimeError('Nested ManyClass row execution is unsupported')
            mask = kwargs['mask']
            prefix = len(X_train) if mask is None else int(np.asarray(mask).sum())
            if progress:
                progress(completed, total_rows, 'starting')
            try:
                result = original_row(estimator, X_train, y_train_codes, X_test, **kwargs)
            finally:
                prefix = None
            completed += 1
            if progress:
                progress(completed, total_rows, 'complete')
            return result

        def wrap(original):
            @functools.wraps(original)
            def call(engine, **kwargs):
                if prefix is None:
                    return original(engine, **kwargs)
                train_rows = len(kwargs['X_train'])
                if not kwargs['only_return_standard_out'] or train_rows != prefix or len(kwargs['X_test']) <= prefix:
                    raise ValueError('Unexpected upstream ManyClass inference layout')
                model = engine.model_caches[kwargs['model_index']].get(kwargs['device'])
                if not type(model).__module__.endswith('tabpfn_v3'):
                    raise ValueError('Forward optimization is verified only for the pinned V3 model')
                # Preserve preprocessing on the COMPLETE train+query prediction
                # matrix; slicing before preprocessing changes transductive steps.
                gpu_pp = kwargs['gpu_preprocessor']
                if gpu_pp is not None:
                    full, labels = inference._prepare_model_inputs(kwargs['device'], engine.force_inference_dtype,
                        kwargs['X_train'], kwargs['X_test'], kwargs['y_train'])
                    full, schema = inference._maybe_run_gpu_preprocessing(full,
                        gpu_preprocessor=gpu_pp, num_train_rows=train_rows, feature_schema=kwargs['feature_schema'])
                    kwargs = dict(kwargs, X_train=full[:train_rows, 0].clone(),
                        X_test=full[train_rows:, 0].clone(), y_train=labels,
                        feature_schema=schema, gpu_preprocessor=None)
                query = kwargs['X_test'][prefix:]
                parts = [original(engine, **dict(kwargs, X_test=query[start:start+query_batch])).cpu()
                         for start in range(0, len(query), query_batch)]
                output = torch.cat(parts, dim=0)
                padding = torch.zeros((prefix, *output.shape[1:]), dtype=output.dtype)
                return torch.cat((padding, output), dim=0).to(kwargs['device'])
            return call

        try:
            if optimize:
                inference.DEFAULT_SAVE_PEAK_MEMORY_FACTOR = 32
                for cls in (inference.InferenceEngineOnDemand, inference.InferenceEngineCachePreprocessing):
                    originals[cls] = cls._call_model
                    cls._call_model = wrap(cls._call_model)
            many.run_row = row
            yield
        finally:
            many.run_row = original_row
            inference.DEFAULT_SAVE_PEAK_MEMORY_FACTOR = original_memory
            for cls, original in originals.items():
                cls._call_model = original
    finally:
        _LOCK.release()
