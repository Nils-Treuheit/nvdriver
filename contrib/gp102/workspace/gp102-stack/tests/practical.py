"""Numerically checked PyTorch operations on the isolated GTX 1080 Ti."""

import os
import runpy
import stat
import sys
from pathlib import Path

node = os.stat("/dev/nvidia0")
if (
    len(sys.argv) != 2
    or not os.getuid()
    or not stat.S_ISCHR(node.st_mode)
    or f"{os.major(node.st_rdev):x}:{os.minor(node.st_rdev):x}" != sys.argv[1]
    or os.path.exists("/dev/nvidia-rs-rmapi-gpu0")
    or os.path.exists("/dev/nvidia1")
):
    raise SystemExit("Expected isolated nvdriver device")

import torch

if (
    torch.cuda.device_count() != 1
    or torch.cuda.get_device_capability(0) != (6, 1)
    or "1080 Ti" not in torch.cuda.get_device_name(0)
):
    raise SystemExit("Expected only the GTX 1080 Ti")

device = torch.device("cuda:0")
print(f"PyTorch {torch.__version__} on {torch.cuda.get_device_name(0)}", flush=True)


def check(name, actual, expected, *, atol=1e-5, rtol=1e-5):
    torch.testing.assert_close(actual, expected, atol=atol, rtol=rtol)
    torch.cuda.synchronize(device)
    print(f"PASS {name}", flush=True)


print("RUN FFT round trip", flush=True)
samples = torch.arange(64, device=device, dtype=torch.float32)
signal = torch.sin(samples * 0.13) + 0.2 * torch.cos(samples * 0.31)
spectrum = torch.fft.rfft(signal)
check("FFT round trip", torch.fft.irfft(spectrum, n=signal.numel()), signal)

print("RUN batched linear solve", flush=True)
matrix = torch.tensor(
    [[[4.0, 1.0], [1.0, 3.0]], [[6.0, -2.0], [-2.0, 4.0]]],
    device=device,
)
solution = torch.tensor([[2.0, -1.0], [1.0, 3.0]], device=device)
rhs = torch.tensor([[7.0, -1.0], [0.0, 10.0]], device=device)
check("batched linear solve", torch.linalg.solve(matrix, rhs.unsqueeze(-1)).squeeze(-1), solution)

print("RUN seeded CUDA RNG", flush=True)
generator = torch.Generator(device=device)
generator.manual_seed(427)
first = torch.rand(65536, device=device, generator=generator)
generator.manual_seed(427)
second = torch.rand(65536, device=device, generator=generator)
check("CUDA RNG repeatability", first, second, atol=0, rtol=0)
check("CUDA RNG uniform mean", first.mean(), first.new_tensor(0.5), atol=0.01, rtol=0)
if not ((first >= 0) & (first < 1)).all().item():
    raise RuntimeError("CUDA RNG returned a sample outside [0, 1)")
print("PASS CUDA RNG bounds", flush=True)

print("RUN sparse CSR times dense matrix", flush=True)
sparse = torch.sparse_csr_tensor(
    torch.tensor([0, 2, 3, 5], device=device),
    torch.tensor([0, 2, 1, 0, 2], device=device),
    torch.tensor([1.0, 2.0, -3.0, 4.0, 5.0], device=device),
    size=(3, 3),
)
dense = torch.tensor([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]], device=device)
expected = torch.tensor([[11.0, 14.0], [-9.0, -12.0], [29.0, 38.0]], device=device)
check("sparse CSR times dense matrix", torch.sparse.mm(sparse, dense), expected)

print("RUN cuDNN convolution and SGD training", flush=True)
runpy.run_path(str(Path(__file__).with_name("train.py")), run_name="__main__")
torch.cuda.synchronize(device)
print("PASS cuDNN convolution and SGD training", flush=True)
