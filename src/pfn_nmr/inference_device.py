"""Choose one working NVIDIA CUDA device for an inference worker."""
from dataclasses import asdict, dataclass
from functools import lru_cache
import json
import os
import re


TORCH_VERSION = '2.8.0'


def supported_torch(version):
    return isinstance(version, str) and re.fullmatch(r'2\.8\.0(?:\+(?:cpu|cu126|cu128|cu129))?', version) is not None


@dataclass(frozen=True)
class ComputeDevice:
    device: str = 'cpu'
    name: str = 'CPU'
    cuda_version: str | None = None
    reason: str = 'cpu_requested'

    @property
    def is_cuda(self):
        return self.device.startswith('cuda:')

    def manifest(self):
        return asdict(self)


def probe(torch):
    version = torch.version.cuda
    excluded = {item.strip() for item in os.getenv('TABPFN_EXCLUDE_DEVICES', '').split(',')}
    if not version or torch.version.hip or 'cuda' in excluded:
        return ComputeDevice(reason='cuda_disabled' if version else 'cuda_build_missing')
    try:
        if not torch.cuda.is_available():
            return ComputeDevice(reason='cuda_unavailable')
        count = torch.cuda.device_count()
    except (RuntimeError, OSError):
        return ComputeDevice(reason='cuda_probe_failed')
    for i in range(count):
        device = f'cuda:{i}'
        try:
            name = torch.cuda.get_device_name(i)
            torch.zeros(1, device=device, dtype=torch.float32).add_(1)
            torch.cuda.synchronize(i)
        except (RuntimeError, OSError):
            continue
        return ComputeDevice(device, name, version, 'cuda_ready')
    return ComputeDevice(reason='cuda_probe_failed')


@lru_cache(maxsize=1)
def detected_device():
    if os.getenv('PFN_NMR_DEVICE', '').strip().lower() == 'cpu':
        return ComputeDevice()
    import torch

    return probe(torch)


def cuda_failure(error):
    import torch

    return isinstance(error, torch.OutOfMemoryError) or any(marker in str(error).lower() for marker in (
        'cuda error', 'cuda out of memory', 'cuda driver error', 'cuda driver version is insufficient',
        'cublas_status_', 'cudnn_status_', 'no available kernel',
    ))


def run_on_device(run, sessions, before_cpu_retry):
    """Restart the entire run on CPU after a CUDA runtime failure."""
    chosen = detected_device()
    sessions.device = chosen
    try:
        run()
    except RuntimeError as error:
        if not chosen.is_cuda or not cuda_failure(error):
            raise
        failure = str(error).splitlines()[0] if str(error) else type(error).__name__
    else:
        return chosen.manifest()

    # The exception traceback and its tensors are released before clearing the cache.
    import torch

    sessions.clear()
    try:
        torch.cuda.empty_cache()
    except RuntimeError:
        pass
    sessions.begin_job()
    sessions.device = cpu = ComputeDevice(reason='cuda_runtime_fallback')
    before_cpu_retry()
    run()
    return {**cpu.manifest(), 'fallback_from': chosen.manifest(), 'fallback_message': failure}


if __name__ == '__main__':
    print(json.dumps(detected_device().manifest(), ensure_ascii=False))
