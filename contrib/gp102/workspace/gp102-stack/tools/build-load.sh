#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
stack=${1:-$PWD}
mkdir -p "$stack/bin"
build() {
    local nv=$2/lib/python$4/site-packages/nvidia
    "$1/bin/nvcc" -std=c++17 -arch=sm_61 --cudart shared -L"$1/lib" \
      -I"$nv/cublas/include" -I"$nv/cudnn/include" tests/load.cu \
      -L"$nv/cublas/lib" -L"$nv/cudnn/lib" -l:libcublas.so.12 -l:libcudnn.so.9 \
      -o "$stack/bin/load$3"
}
build "$stack/cuda" "$stack/.venv" 126 3.12
build /usr/local/cuda-12.8 "$stack/../gp102-cu128/.venv" 128 3.13
