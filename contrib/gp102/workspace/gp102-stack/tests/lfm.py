"""Run inside the private GP102 device namespace only."""
import ctypes as C
import os
import sys
import runpy

mode, expected = sys.argv[1:]
node = os.stat('/dev/nvidia0')
if os.getuid() == 0 or f'{os.major(node.st_rdev):x}:{os.minor(node.st_rdev):x}' != expected or os.path.exists('/dev/nvidia1'):
    raise SystemExit('Wrong device namespace')
def check(fn, *args):
    code = fn(*args)
    if code:
        raise RuntimeError(f'{fn.__name__} failed with status {code}')

drv = C.CDLL('libcuda.so.1')
check(drv.cuInit, 0)
bus = C.create_string_buffer(64)
count = C.c_int()
check(drv.cuDeviceGetCount, C.byref(count))
check(drv.cuDeviceGetPCIBusId, bus, 64, 0)
if count.value != 1 or bus.value != b'0000:05:00.0':
    raise SystemExit('Expected the single GP102 device')
import torch
print(torch.__version__, torch.cuda.get_device_name(), torch.cuda.get_arch_list())
if torch.cuda.get_device_capability() != (6,1):
    raise RuntimeError('Expected Pascal')
x = torch.ones(512,512,device='cuda')
if not torch.all(x @ x == 512).item():
    raise RuntimeError('GEMM mismatch')
print('PASS GPU GEMM')
if mode == 'lfm':
    import transformers
    from transformers import AutoModelForImageTextToText
    from PIL import Image
    print('Transformers',transformers.__version__,'LFM3-VL-2B')
    opts = dict(local_files_only=True,trust_remote_code=False)
    from transformers import Lfm3VlProcessor, AutoTokenizer, Qwen2VLImageProcessor, Qwen3VLVideoProcessor
    from pathlib import Path
    import json
    folder = Path(os.environ.get('GP102_MODEL','/mnt/HDD1/unsloth_and_hugging_face_models/huggingface/hub/models--LiquidAI--LFM3-VL-2B/snapshots/23387beda43c60310348e83e25f78f33c3140d3a'))
    cfg = json.loads((folder/'processor_config.json').read_text())
    params = {k:v for k,v in cfg['image_processor'].items() if k not in ('auto_map','image_processor_type')}
    processor = Lfm3VlProcessor(image_processor=Qwen2VLImageProcessor(**params),
        tokenizer=AutoTokenizer.from_pretrained(folder, **opts), video_processor=Qwen3VLVideoProcessor(),
        chat_template=(folder/'chat_template.jinja').read_text())
    model = AutoModelForImageTextToText.from_pretrained(folder, **opts, dtype=torch.float16,
        device_map={'':'cuda:0'},attn_implementation='eager').eval()
    if any(not p.is_cuda for p in model.parameters()):
        raise RuntimeError('Model offloaded')
    import subprocess
    print('GPU process',os.getpid(),'allocated MiB',torch.cuda.memory_allocated()//2**20)
    smi = '/opt/nvdriver-1080ti/580.178.04/usr/bin/nvidia-smi'
    for query in ('--query-compute-apps=pid,used_memory','--query-gpu=memory.used,utilization.gpu,temperature.gpu'):
        res = subprocess.run([smi,query,'--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=10)
        print('NVML',query,res.returncode,repr(res.stdout.strip()))
    inputs = processor.apply_chat_template([{'role':'user','content':[
        {'type':'image','image':Image.new('RGB',(384,384),'red')},
        {'type':'text','text':'What color fills this image? Answer with one color.'}]}],
        add_generation_prompt=True, enable_thinking=False, tokenize=True, return_dict=True,return_tensors='pt')
    if 'pixel_values' not in inputs:
        raise RuntimeError('Missing image input')
    inputs = inputs.to('cuda',dtype=torch.float16)
    with torch.inference_mode():
        out = model.generate(**inputs,max_new_tokens=64,do_sample=False)
    torch.cuda.synchronize()
    answer = processor.batch_decode(out[:,inputs.input_ids.size(1):],skip_special_tokens=True)[0]
    answer = answer.split('</think>')[-1].strip()
    print('LFM3-VL final answer:',repr(answer))
    if answer.lower().strip(' .!\n*') != 'red':
        raise RuntimeError('Expected red')
    print('PASS LFM3-VL GPU image inference')
