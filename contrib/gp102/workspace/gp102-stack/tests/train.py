import os, sys, stat
node = os.stat('/dev/nvidia0')
if (not os.getuid() or not stat.S_ISCHR(node.st_mode)
    or f'{os.major(node.st_rdev):x}:{os.minor(node.st_rdev):x}' != sys.argv[1]
    or os.path.exists('/dev/nvidia-rs-rmapi-gpu0') or os.path.exists('/dev/nvidia1')):
    raise SystemExit('Expected isolated nvdriver device')
import torch
if torch.cuda.device_count()!=1 or torch.cuda.get_device_capability(0)!=(6,1) or '1080 Ti' not in torch.cuda.get_device_name(0):
    raise SystemExit('Expected only the GTX 1080 Ti')
print(torch.__version__, torch.cuda.get_device_name(0), torch.backends.cudnn.version(), flush=True)
if not torch.backends.cudnn.is_available():
    raise RuntimeError('cuDNN missing')
x=torch.ones((8,1,16,16),device='cuda')
w=torch.nn.Parameter(torch.full((4,1,3,3),0.125,device='cuda'))
opt=torch.optim.SGD([w],lr=0.05)
losses=[]
for i in range(10):
    opt.zero_grad()
    y=torch.ops.aten.cudnn_convolution.default(x,w,[0,0],[1,1],[1,1],1,False,True,False)
    reference=y.detach()
    y=torch.nn.functional.conv2d(x,w)
    if not torch.allclose(y,reference):
        raise RuntimeError("cuDNN and conv2d disagree")
    loss=y.square().mean()
    loss.backward()
    opt.step()
    losses.append(loss.item())
torch.cuda.synchronize()
if not (losses[0]==1.265625 and 0 <= losses[-1] < losses[0]/10):
    raise RuntimeError(losses)
print('PyTorch cuDNN convolution and SGD passed',losses)
