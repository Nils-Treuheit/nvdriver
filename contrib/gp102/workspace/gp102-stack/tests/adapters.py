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
from collections import OrderedDict
import bitsandbytes as bnb
from peft import LoraConfig, get_peft_model

if bnb.__version__ != '0.48.2':
    raise RuntimeError('Expected bitsandbytes 0.48.2')
layer = bnb.nn.Linear4bit(256, 128, bias=False, device='cuda',
                           quant_type='nf4', compute_dtype=torch.float32)
x = torch.randn(32, 256, device='cuda')
reference = torch.nn.functional.linear(x, layer.weight.detach().clone())
layer.to('cuda')
weight = layer.weight
if (not weight.is_cuda or not weight.bnb_quantized or weight.dtype != torch.uint8
        or weight.quant_state.quant_type != 'nf4' or weight.requires_grad):
    raise RuntimeError('Expected a frozen packed NF4 CUDA weight')
packed = weight.data.clone()
decoded = bnb.functional.dequantize_4bit(weight.data, weight.quant_state)
before = layer(x).detach()
torch.testing.assert_close(before, torch.nn.functional.linear(x, decoded), atol=1e-4, rtol=1e-4)
error = ((before - reference).norm() / reference.norm()).item()
if not error < 0.2:
    raise RuntimeError(f'Excessive NF4 relative error {error}')
print(f'PASS CUDA NF4 relative error {error:.4f}')

base = torch.nn.Sequential(OrderedDict(proj=layer))
base.is_loaded_in_4bit = weight.bnb_quantized
config = LoraConfig(r=8, lora_alpha=16, target_modules=['proj'], lora_dropout=0.0)
model = get_peft_model(base, config)
trainable = {n: p for n, p in model.named_parameters() if p.requires_grad}
if len(trainable) != 2 or any('lora_' not in n or not p.is_cuda for n, p in trainable.items()):
    raise RuntimeError('Expected only CUDA LoRA A and B trainable')
original = {n: p.detach().clone() for n, p in trainable.items()}
optimizer = torch.optim.SGD(trainable.values(), lr=0.5)
for _ in range(3):
    optimizer.zero_grad(set_to_none=True)
    loss = torch.nn.functional.mse_loss(model(x), reference)
    loss.backward()
    if any(p.grad is None or not torch.isfinite(p.grad).all() for p in trainable.values()):
        raise RuntimeError('Invalid LoRA gradients')
    optimizer.step()
after = model(x).detach()
torch.cuda.synchronize()
if any(torch.equal(original[n], p) for n, p in trainable.items()):
    raise RuntimeError('LoRA weights did not update')
if not (after - reference).norm() < (before - reference).norm():
    raise RuntimeError('LoRA did not improve reconstruction')
if layer.weight.requires_grad or not torch.equal(layer.weight.data, packed):
    raise RuntimeError('Base weights changed')
torch.testing.assert_close(bnb.functional.dequantize_4bit(layer.weight.data, layer.weight.quant_state),
                           decoded, atol=0, rtol=0)
print('PASS PEFT LoRA update, reduced error and frozen NF4 base')
