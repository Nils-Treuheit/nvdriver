"""Run only in the isolated GP102 launcher."""
import ctypes as C
import os

if os.geteuid() == 0 or os.path.exists('/dev/nvidia1') or os.major(os.stat('/dev/nvidia0').st_rdev) != 10:
    raise SystemExit('Expected the private nvdriver namespace')

driver = C.CDLL('libcuda.so.1')
count = C.c_int()
bus = C.create_string_buffer(64)
if (driver.cuInit(0) or driver.cuDeviceGetCount(C.byref(count)) or count.value != 1
        or driver.cuDeviceGetPCIBusId(bus, 64, 0) or bus.value != b'0000:05:00.0'):
    raise SystemExit('Expected only the GP102 at 0000:05:00.0')

import torch

if (torch.__version__ != '2.7.1+cu126' or torch.cuda.get_device_capability() != (6, 1)
        or 'GTX 1080 Ti' not in torch.cuda.get_device_name()):
    raise SystemExit('Expected GTX 1080 Ti and torch 2.7.1+cu126')

torch.cuda.manual_seed(102)
from torch.backends.cuda import SDPAParams, can_use_efficient_attention
from torch.nn.attention import SDPBackend, sdpa_kernel
from torch.nn.functional import scaled_dot_product_attention

shape = (2, 4, 128, 64)
inputs = [torch.randn(shape, device='cuda', dtype=torch.float16, requires_grad=True)
          for _ in range(3)]
upstream = torch.randn_like(inputs[0])
q, k, v = reference = [t.detach().float().requires_grad_() for t in inputs]
mask = torch.ones((128, 128), device='cuda', dtype=torch.bool).triu(1)
scores = (q @ k.transpose(-2, -1)) / 8
expected = scores.masked_fill(mask, -torch.inf).softmax(-1) @ v
gradients = torch.autograd.grad(expected, reference, upstream.float())

for backend in (SDPBackend.MATH, SDPBackend.EFFICIENT_ATTENTION):
    with sdpa_kernel(backend):
        if backend == SDPBackend.EFFICIENT_ATTENTION:
            params = SDPAParams(*inputs, None, 0.0, True, False)
            if not can_use_efficient_attention(params, debug=True):
                print('SKIP efficient SDPA unsupported for this CUDA build, GPU or shape')
                continue
        result = scaled_dot_product_attention(*inputs, dropout_p=0.0, is_causal=True)
        grads = torch.autograd.grad(result, inputs, upstream)
        torch.cuda.synchronize()
        for value, ref in zip((result, *grads), (expected, *gradients), strict=True):
            if not value.is_cuda or not torch.isfinite(value).all():
                raise RuntimeError(f'{backend} invalid CUDA output or gradient')
            torch.testing.assert_close(value.float(), ref, atol=0.005, rtol=0.01)
        print('PASS', backend, 'causal FP16 output and gradients vs CUDA FP32')
