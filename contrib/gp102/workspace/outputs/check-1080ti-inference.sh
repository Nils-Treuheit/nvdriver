#!/usr/bin/env bash
# Run one CUDA 12.8 probe in nvdriver's private device namespace.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

if (( EUID != 0 )) || [[ ! ${SUDO_UID:-} =~ ^[1-9][0-9]*$ || ! ${SUDO_GID:-} =~ ^[0-9]+$ ]]; then
    printf 'Run with sudo from your normal user account.\n' >&2
    exit 1
fi

inference=$(dirname "$(realpath "$0")")/gp102-inference
bdf=0000:05:00.0
opt=/opt/nvdriver-1080ti
cuda=/usr/local/cuda-12.8
r580="$opt/580.178.04/usr/lib/x86_64-linux-gnu"
log=$(mktemp /var/log/nvdriver-1080ti-cuda.XXXXXXXX.log)
chmod 0644 "$log"
exec > >(tee -a "$log") 2>&1
printf 'Log: %s\n' "$log"

stop() { printf 'STOP: %s\n' "$*" >&2; exit 1; }
trace=${NV_RS_CUDA_TRACE:-0}
[[ "$trace" == 0 || "$trace" == 1 ]] || stop "NV_RS_CUDA_TRACE must be 0 or 1."
[[ $(readlink "/sys/bus/pci/devices/$bdf/driver") == */nvidia_rs ]] ||
    stop "The GTX 1080 Ti is not bound to nvdriver."
[[ $(</sys/module/nvidia_rs/parameters/pci_target) == "$bdf" ]] ||
    stop "nvdriver is not restricted to the GTX 1080 Ti."
[[ $(readlink /sys/bus/pci/devices/0000:0c:00.0/driver) == */amdgpu ]] ||
    stop "The AMD display driver is not active."
taint=$(</proc/sys/kernel/tainted)
(( (taint & 128) == 0 )) || stop "The kernel has recorded an oops."
stuck=$(ps -eo stat,comm | awk '$1 ~ /^D/ && $2 ~ /nvidia|nouveau|nv_open/ { print }')
[[ -z "$stuck" ]] || stop "A graphics driver task is stuck: $stuck"

for node in /dev/nvidia-rs-{rmapi-ctl,rmapi-gpu0,uvm}; do
    [[ -c "$node" ]] || stop "Missing nvdriver device node: $node"
done
[[ -r "$r580/libcuda.so.1" && -x "$inference" && -x "$cuda/bin/nvcc" ]] ||
    stop "The staged CUDA probe or R580 runtime is missing."
"$cuda/bin/nvcc" --version | grep -q 'release 12\.8' ||
    stop "The toolkit at $cuda is not CUDA 12.8."

project=$(dirname "$(dirname "$inference")")
roots=("$project"/gp102-cu128/.venv/lib/python3.*/site-packages/nvidia)
(( ${#roots[@]} == 1 )) || stop 'Expected one native CUDA environment'
libs=${roots[0]}
paths="$r580:$libs/cuda_runtime/lib:$libs/cublas/lib:$libs/cudnn/lib:$libs/cuda_nvrtc/lib"
device_id=$(stat -c '%t:%T' /dev/nvidia-rs-rmapi-gpu0)
payload=("$inference" "$device_id")
case ${1:-native} in
    native)
        for lib in cuda_runtime/lib/libcudart.so.12 cublas/lib/libcublas.so.12 cudnn/lib/libcudnn.so.9; do
            [[ -r "$libs/$lib" ]] || stop "Missing isolated $lib"
        done ;;
    torch|practical)
        program=train.py
        if [[ $1 == practical ]]; then program=practical.py; fi
        paths=$r580
        payload=("$project/gp102-ai/.venv/bin/python" -I -u "$project/gp102-ai/$program" "$device_id") ;;
    *) stop "Expected native, torch or practical" ;;
esac
stage=$(mktemp -d /tmp/nvdriver-1080ti-cuda.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
probe=(/usr/bin/python3 -I "$opt/rmapi_namespace_launcher.py" \
    --gpu-node 0=/dev/nvidia-rs-rmapi-gpu0 --bdf "0=$bdf" \
    --workdir "$stage/ns" --user "$SUDO_UID:$SUDO_GID" -- /usr/bin/env \
    "CUDA_HOME=$cuda" CUDA_VISIBLE_DEVICES=0 "LD_LIBRARY_PATH=$paths" \
    "${payload[@]}")
if [[ "$trace" == 1 ]]; then
    command -v strace >/dev/null || stop "strace is required for the requested CUDA diagnostic."
    syscall_log=$(mktemp /var/log/nvdriver-1080ti-cuda-syscalls.XXXXXXXX.log)
    chmod 0644 "$syscall_log"
    printf 'CUDA syscall trace: %s\n' "$syscall_log"
    probe=(/usr/bin/strace -f -ttt -T -yy -s 256 \
        -e trace=ioctl,openat,close,mmap,munmap,poll,ppoll,read,write,futex \
        -o "$syscall_log" "${probe[@]}")
fi
if timeout --kill-after=2s 25s "${probe[@]}"; then
    printf 'GTX 1080 Ti workload passed (%s)\n' "${1:-native}"
else
    rc=$?
    case "$rc" in
        124)
            if [[ "$trace" == 1 ]]; then
                printf 'Last CUDA syscalls before timeout:\n' >&2
                tail -n 80 "$syscall_log" >&2 || true
            fi
            stop "CUDA probe exceeded the 25-second timeout (exit 124)." ;;
        137) stop "The probe or timeout wrapper was killed (exit 137). Check the kernel log before retrying." ;;
        *) stop "CUDA probe exited with status $rc. Check its output before retrying." ;;
    esac
fi
