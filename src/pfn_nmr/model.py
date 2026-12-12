"""Explicit local official V3 adapter; one mutable classifier per Context session."""
from __future__ import annotations

import importlib.metadata
import hashlib
import os
import time
from pathlib import Path

import numpy as np

from .features import FeatureState, canonical_hash
from .inference_device import ComputeDevice
from .checkpoint_identity import EXPECTED_WEIGHT_SHA
from .store import file_hash

ADAPTER_IMPLEMENTATION_SHA = file_hash(Path(__file__))


class VerifiedCheckpoint:
    """Reuse one checksum during an execution while checking file identity."""

    def __init__(self, path, expected_sha256):
        from .model_registry import identity

        self.path = Path(path).resolve()
        self.stamp = identity(self.path)
        self.sha256 = file_hash(self.path)
        self.check(self.path, expected_sha256)

    def check(self, path, expected_sha256):
        from .model_registry import identity

        path = Path(path).resolve()
        if path != self.path or self.sha256 != expected_sha256 or identity(path) != self.stamp:
            raise ValueError("Checkpoint checksum or file identity mismatch")
        return self.sha256


def configure_cpu_context(rows):
    """Synchronize the pinned upstream singleton in our serial worker.

    Changing an environment variable alone does not update settings already
    constructed by TabPFN in an earlier Context session.
    """
    if type(rows) is not int or rows<2:
        raise ValueError('Context requires at least two reference rows')
    enabled=rows>1000
    os.environ['TABPFN_ALLOW_CPU_LARGE_DATASET']='1' if enabled else '0'
    from tabpfn.settings import settings
    settings.tabpfn.allow_cpu_large_dataset=enabled


def process_peak_bytes():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        query = ctypes.windll.psapi.GetProcessMemoryInfo
        query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        query.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        if not query(current(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError()
        return int(counters.PeakWorkingSetSize)
    import resource
    import sys
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


class TabPFN3Session:
    def __init__(self, *, checkpoint, threads=2, estimators=1, class_strategy="native", code_rows=8, progress=None, model_binding=None,
                 verified_checkpoint=None, device=None):
        self.checkpoint = Path(checkpoint)
        self.model_binding = model_binding
        self.verified_checkpoint = verified_checkpoint
        self.compute = device if device is not None else ComputeDevice()
        self.threads, self.estimators = threads, estimators
        self.prepared = False
        if class_strategy not in {"native", "manyclass"}:
            raise ValueError("Unknown class strategy")
        if type(code_rows) is not int or code_rows not in (4, 8, 16):
            raise ValueError("ManyClass code rows must be 4, 8 or 16")
        self.class_strategy, self.code_rows, self.progress = class_strategy, code_rows, progress

    def prepare(self, *, context, protocol, variant="full"):
        if self.prepared:
            raise RuntimeError("Create a new session for a different Context")
        if context.get("base_protocol_hash") != canonical_hash(protocol):
            raise ValueError("Context and feature protocol semantics do not match")
        classes = context["classes"]
        if len(classes) > 160 and self.class_strategy != "manyclass":
            raise ValueError("V3 native limit is 160 classes; validated ManyClass adapter required, no truncation")
        if len(classes) > 584:
            raise ValueError("ManyClass has only been validated for up to 584 output classes")
        if len(classes) < 2 or set(context["y"].tolist()) != set(range(len(classes))):
            raise ValueError("Context must contain every selected output class")
        if self.threads < 1 or self.estimators < 1:
            raise ValueError("Invalid resource settings")
        self.schema_hash = context["schema_hash"]
        expected = self.model_binding['expected_sha256'] if self.model_binding else EXPECTED_WEIGHT_SHA
        checkpoint_hash = (self.verified_checkpoint.check(self.checkpoint, expected)
                           if self.verified_checkpoint else file_hash(self.checkpoint))
        if checkpoint_hash != expected:
            raise ValueError("Checkpoint checksum mismatch")
        os.environ["TABPFN_DISABLE_TELEMETRY"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        # Explicit user counts may exceed the upstream CPU default. Keep
        # the model's own feature/class/pretraining capability validation.
        configure_cpu_context(len(context['X']))
        import torch
        from tabpfn import TabPFNClassifier
        from tabpfn.constants import ModelVersion
        if self.model_binding:
            # Share the pinned upstream checkpoint cache with its actual loader.
            from tabpfn.model_loading import _load_checkpoint_cached, Checkpoint
            resolved=str(self.checkpoint.resolve())
            metadata=_load_checkpoint_cached(resolved,Checkpoint(resolved).identity())
            if metadata.get('architecture_name')!='tabpfn_v3':
                raise ValueError('微调权重不是已登记的TabPFN V3标准架构checkpoint')

        torch.set_num_threads(self.threads)
        # Thread inter-op settings are process-global and must be set before the
        # first session; subsequent sessions in this serial local worker reuse it.
        if not getattr(torch, "_pfn_nmr_interop_set", False):
            torch.set_num_interop_threads(1)
            torch._pfn_nmr_interop_set = True
        t = time.perf_counter()
        self.state = FeatureState.fit(context["X"], context["sample_ids"], protocol, variant)
        self.manyclass = len(classes) > 160
        self.clf = TabPFNClassifier.create_default_for_version(ModelVersion.V3,
            model_path=str(self.checkpoint), device=self.compute.device, n_estimators=self.estimators,
            auto_scale_n_estimators=False, random_state=20261031,
            n_preprocessing_jobs=1, fit_mode="low_memory" if self.manyclass else "fit_preprocessors")
        extension_manifest = None
        if self.manyclass:
            from .manyclass import verify_dependencies
            from tabpfn_extensions.many_class import ManyClassClassifier
            from tabpfn_extensions.many_class._strategies import CodebookConfig, RowWeightingConfig, AggregationConfig
            extension_manifest = verify_dependencies()
            self.clf = ManyClassClassifier(self.clf, alphabet_size=160, n_estimators=self.code_rows,
                random_state=20261031, codebook_config=CodebookConfig(strategy="legacy_rest", legacy_filter_rest_train=False),
                row_weighting_config=RowWeightingConfig(mode="none"),
                aggregation_config=AggregationConfig(log_likelihood=True, legacy_mask_rest_log_agg=True))
        self.clf.fit(self.state.transform(context["X"]), context["y"])
        # The pinned classifier validates its real class limit during fit.
        # Inspect the fitted config; inspecting it before fit builds a model
        # that upstream fit then discards and initializes again.
        if not self.manyclass and len(classes) > self.clf.get_inference_config().MAX_NUMBER_OF_CLASSES:
            raise ValueError("Selected vocabulary exceeds actual native model capability")
        if not np.array_equal(self.clf.classes_, np.arange(len(classes))):
            raise ValueError("Model output columns do not match task vocabulary")
        self.fingerprint = canonical_hash({"schema_hash": self.schema_hash, "state": self.state.manifest(),
            "context_x_sha256": hashlib.sha256(np.ascontiguousarray(context["X"]).tobytes()).hexdigest(),
            "context_y": context["y"].tolist(), "classes": classes,
            "checkpoint_sha256": checkpoint_hash, "adapter_sha256": ADAPTER_IMPLEMENTATION_SHA, "estimators": self.estimators,
            "class_strategy": self.class_strategy, "manyclass": extension_manifest,
            "code_rows": self.code_rows if self.manyclass else None,
            "codebook_sha256": hashlib.sha256(self.clf.code_book_.tobytes()).hexdigest() if self.manyclass else None,
            "tabpfn": importlib.metadata.version("tabpfn"), "torch": importlib.metadata.version("torch"),
            "device": self.compute.device, "threads": self.threads, "seed": 20261031})
        if self.model_binding:self.fingerprint=canonical_hash({'context_session':self.fingerprint,'model_binding':self.model_binding})
        self.classes = list(classes)
        self.model_manifest = {"model_version": "TabPFN-3.0", "checkpoint_sha256": checkpoint_hash,
            "adapter_sha256": ADAPTER_IMPLEMENTATION_SHA,
            "device": self.compute.device, "compute": self.compute.manifest(), "threads": self.threads, "estimators": self.estimators,
            "cpu_context_limit":None,"context_warning_rows":10000,"allow_cpu_large_dataset":len(context['X'])>1000,
            "class_strategy": "manyclass" if self.manyclass else "native", "manyclass": extension_manifest,
            "code_rows": self.code_rows if self.manyclass else None,
            "codebook_statistics": self.clf.codebook_statistics_ if self.manyclass else None,
            "forward_optimization": "preserve preprocessing; omit discarded Context predictions; query batch128" if self.manyclass else None,
            "packages": {name: importlib.metadata.version(name) for name in ["tabpfn", "torch", "numpy", "scikit-learn"]}}
        self.prepared = True
        if self.model_binding:self.model_manifest.update(model_id=self.model_binding['model_id'],binding=self.model_binding,weight_kind=self.model_binding.get('weight_kind','fine_tuned'))
        self.prepare_seconds_excluding_imports = time.perf_counter() - t
        return self

    def predict(self, matrix, *, schema_hash):
        if not self.prepared:
            raise RuntimeError("Session is not prepared")
        if schema_hash != self.schema_hash:
            raise ValueError("Feature schema mismatch, even if matrix dimensions match")
        if self.manyclass:
            from .manyclass import prediction_scope
            with prediction_scope(progress=self.progress, total_rows=self.code_rows):
                result = self.clf.predict_proba(self.state.transform(matrix))
        else:
            result = self.clf.predict_proba(self.state.transform(matrix))
        if result.shape != (len(matrix), len(self.classes)) or not np.isfinite(result).all() or (result < 0).any() or (result > 1).any() or not np.allclose(result.sum(axis=1), 1, atol=1e-5):
            raise ValueError("Invalid model probability output")
        return result
