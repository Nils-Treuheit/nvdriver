#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
mkdir -p bin
nv=$PWD/.venv/lib/python3.12/site-packages/nvidia
cuda/bin/nvcc -std=c++17 -arch=sm_61 --cudart shared -L"$PWD/cuda/lib" -I"$nv/cublas/include" -I"$nv/cudnn/include" tests/native.cu -L"$nv/cublas/lib" -L"$nv/cudnn/lib" -l:libcublas.so.12 -l:libcudnn.so.9 -o bin/native
