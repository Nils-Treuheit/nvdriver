"""Checked, sustained workloads for the isolated cu126 stack."""
import ctypes as C
import os
from pathlib import Path
import runpy
import sys
import time

mode, expected, seconds, parallel = sys.argv[1:]
seconds, parallel = int(seconds), int(parallel)
node = os.stat('/dev/nvidia0')
if (not os.getuid() or os.major(node.st_rdev) != 10 or
        f'{os.major(node.st_rdev):x}:{os.minor(node.st_rdev):x}' != expected or
        os.path.exists('/dev/nvidia1') or os.path.exists('/dev/nvidia-rs-rmapi-gpu0')):
    raise SystemExit('Expected isolated nvdriver device')
driver = C.CDLL('libcuda.so.1')
count, bus = C.c_int(), C.create_string_buffer(64)
if (driver.cuInit(0) or driver.cuDeviceGetCount(C.byref(count)) or count.value != 1
        or driver.cuDeviceGetPCIBusId(bus, 64, 0) or bus.value != b'0000:05:00.0'):
    raise SystemExit('Expected only the GP102 at 0000:05:00.0')

import torch

if (torch.__version__ != '2.7.1+cu126' or torch.cuda.get_device_capability() != (6, 1)
        or torch.backends.cudnn.version() != 90501):
    raise SystemExit('Unexpected PyTorch, cuDNN or GPU architecture')
if mode not in ('practical', 'attention', 'adapters', 'lfm'):
    raise SystemExit('Unknown phase')

# First run the unchanged acceptance check. Reuse its validated model and weights.
path = Path(__file__).with_name(mode + '.py')
sys.argv = [str(path), 'lfm', expected] if mode == 'lfm' else [str(path), expected]
base = runpy.run_path(str(path), run_name='__main__')


def practical():
    n = 16 * parallel
    x = torch.randn(n, 32, 96, 96, device='cuda')
    weights = torch.randn(64, 32, 3, 3, device='cuda', requires_grad=True)
    optimizer = torch.optim.SGD([weights], lr=.01)
    signal = torch.randn(parallel, 512, 2048, device='cuda')

    def step():
        optimizer.zero_grad(set_to_none=True)
        loss = torch.nn.functional.conv2d(x, weights).square().mean()
        loss.backward()
        optimizer.step()
        restored = torch.fft.irfft(torch.fft.rfft(signal))
        if not torch.isfinite(loss).item() or not torch.isfinite(weights.grad).all().item():
            raise RuntimeError('Invalid SGD loss or gradients')
        torch.testing.assert_close(restored, signal, atol=1e-5, rtol=1e-5)
    return step


def attention():
    from torch.nn.attention import SDPBackend, sdpa_kernel
    from torch.nn.functional import scaled_dot_product_attention
    from torch.backends.cuda import SDPAParams, can_use_efficient_attention
    qkv = [torch.randn(parallel, 8, 512, 64, device='cuda', dtype=torch.float16,
                       requires_grad=True) for _ in range(3)]
    use_efficient = can_use_efficient_attention(SDPAParams(*qkv, None, 0.0, True, False))
    backend = SDPBackend.EFFICIENT_ATTENTION if use_efficient else SDPBackend.MATH
    print('Sustained attention backend', backend)
    with torch.no_grad(), sdpa_kernel(SDPBackend.MATH):
        reference = scaled_dot_product_attention(*(x.float() for x in qkv), is_causal=True)

    def step():
        with sdpa_kernel(backend):
            y = scaled_dot_product_attention(*qkv, is_causal=True)
            gradients = torch.autograd.grad(y.float().square().sum(), qkv)
        torch.testing.assert_close(y.float(), reference, atol=.005, rtol=.01)
        if not all(torch.isfinite(g).all().item() for g in gradients):
            raise RuntimeError('Invalid attention gradient')
    return step


def adapters():
    model, layer = base['model'], base['layer']
    x = torch.randn(parallel, 4096, 256, device='cuda')
    with torch.no_grad():
        target = torch.nn.functional.linear(x, base['decoded'])
    params = list(base['trainable'].values())

    def step():
        loss = (model(x) - target).square().mean()
        grads = torch.autograd.grad(loss, params)
        if not torch.isfinite(loss).item() or not all(torch.isfinite(g).all().item() for g in grads):
            raise RuntimeError('Invalid LoRA forward or backward result')
        if not torch.equal(layer.weight.data, base['packed']):
            raise RuntimeError('NF4 weights changed')
    return step


def lfm():
    model, processor = base['model'], base['processor']
    # Each input contains one image. Repeat the text and all image patches in order.
    batch = {k: v.repeat(parallel, *([1] * (v.ndim - 1)))
             for k, v in base['inputs'].items()}
    prefix = batch['input_ids'].size(1)

    @torch.inference_mode()
    def step():
        out = model.generate(**batch, max_new_tokens=64, do_sample=False)
        answers = processor.batch_decode(out[:, prefix:], skip_special_tokens=True)
        if len(answers) != parallel or any(
                answer.split('</think>')[-1].strip().lower().strip(' .!\n*') != 'red'
                for answer in answers):
            raise RuntimeError(f'LFM3-VL batch mismatch: {answers!r}')
    return step


step = {'practical': practical, 'attention': attention, 'adapters': adapters, 'lfm': lfm}[mode]()
step()
torch.cuda.synchronize()
torch.cuda.reset_peak_memory_stats()
print(f'LOAD {mode} batch multiplier={parallel} target={seconds}s')
start = time.monotonic()
completed = 0
while completed < 2 or time.monotonic() - start < seconds:
    step()
    torch.cuda.synchronize()
    completed += 1
elapsed = time.monotonic() - start
print(f'PASS {mode} {completed} completed batches in {elapsed:.2f}s '
      f'({completed/elapsed:.2f} batches/s), peak allocated {torch.cuda.max_memory_allocated()//2**20} MiB')
