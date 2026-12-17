"""Install NVIDIA's pinned CUDA 12.6 development tools into this project only."""
import hashlib, json, pathlib, subprocess, tempfile
root = pathlib.Path(__file__).resolve().parents[1]
manifest = json.loads((root / 'cuda.json').read_text())
dest = root / 'cuda'
dest.mkdir(exist_ok=True)
for component in ('cuda_cccl','cuda_cudart','cuda_nvcc'):
    entry = manifest[component]['linux-x86_64']
    with tempfile.NamedTemporaryFile() as f:
        subprocess.run(['curl','-fsSL','--retry','3','https://developer.download.nvidia.com/compute/cuda/redist/'+entry['relative_path'],'-o',f.name],check=True)
        if hashlib.file_digest(f,'sha256').hexdigest() != entry['sha256']:
            raise ValueError(component + ' checksum mismatch')
        subprocess.run(['tar','-xJf',f.name,'--strip-components=1','-C',str(dest)],check=True)
    print('Verified',component, flush=True)
