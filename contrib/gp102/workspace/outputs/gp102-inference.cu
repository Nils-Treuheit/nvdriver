#include <cuda_runtime.h>
#include <cublas_v2.h>
#include <cstdio>
#include <cudnn.h>
#include <cstring>
#include <vector>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#define GPU(expr) do { auto e = (expr); if (e != 0) { fprintf(stderr, "%s failed (%d)\n", #expr, int(e)); return 1; } } while (0)
__global__ void relu(float *x, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) x[i] = fmaxf(0.f, x[i]);
}
int main(int argc, char **argv) {
    // Refuse execution outside the private nvdriver namespace.
    struct stat node;
    char expected[64];
    if (argc != 2 || stat("/dev/nvidia0", &node) || !S_ISCHR(node.st_mode)) return 2;
    snprintf(expected,sizeof expected,"%x:%x",major(node.st_rdev),minor(node.st_rdev));
    if (strcmp(argv[1],expected)) return 2;
    if (!getuid() || access("/dev/nvidia1", F_OK) == 0 ||
        access("/dev/nvidia-rs-rmapi-gpu0", F_OK) == 0) return 2;
    int count, runtime;
    char pci[32] = {};
    GPU(cudaGetDeviceCount(&count));
    if (count != 1) return 2;
    GPU(cudaDeviceGetPCIBusId(pci, sizeof pci, 0));
    GPU(cudaRuntimeGetVersion(&runtime));
    if (strcmp(pci, "0000:05:00.0") || runtime != 12080) return 2;
    // Two-layer XOR classifier. Each pair of hidden units computes
    // ReLU(x-y), ReLU(y-x). The output averages 128 such pairs.
    constexpr int batch = 8192, width = 256;
    std::vector<float> x(batch*2), w(width*2), v(width, 2.f/width), y(batch);
    for (int i=0; i<batch; ++i) {
        x[2*i] = i&1;
        x[2*i+1] = (i>>1)&1;
    }
    for (int i=0; i<width; ++i) {
        w[i] = (i&1) ? -1.f : 1.f;
        w[i+width] = -w[i];
    }
    float *dx,*dw,*dv,*dy,*hidden;
    GPU(cudaMalloc(&dx,x.size()*4));
    GPU(cudaMalloc(&dw,w.size()*4));
    GPU(cudaMalloc(&dv,v.size()*4));
    GPU(cudaMalloc(&dy,y.size()*4));
    GPU(cudaMalloc(&hidden,batch*width*4));
    GPU(cudaMemcpy(dx,x.data(),x.size()*4,cudaMemcpyHostToDevice));
    GPU(cudaMemcpy(dw,w.data(),w.size()*4,cudaMemcpyHostToDevice));
    GPU(cudaMemcpy(dv,v.data(),v.size()*4,cudaMemcpyHostToDevice));
    cublasHandle_t h;
    GPU(cublasCreate(&h));
    const float one=1, zero=0;
    for (int pass=0; pass<128; ++pass) {
        GPU(cublasSgemm(h,CUBLAS_OP_N,CUBLAS_OP_N,width,batch,2,&one,dw,width,dx,2,&zero,hidden,width));
        relu<<<batch, width>>>(hidden,batch*width);
        GPU(cudaGetLastError());
        GPU(cublasSgemm(h,CUBLAS_OP_N,CUBLAS_OP_N,1,batch,width,&one,dv,1,hidden,width,&zero,dy,1));
        GPU(cudaMemcpy(y.data(),dy,y.size()*4,cudaMemcpyDeviceToHost));
        for (int i=0; i<batch; ++i)
            if (y[i] != ((i ^ (i>>1)) & 1)) {
                fprintf(stderr,"Mismatch pass %d sample %d got %g\n", pass,i,y[i]);
                return 1;
            }
    }
    GPU(cublasDestroy(h));
    puts("cuBLAS + ReLU predictions verified");
    fflush(stdout);
    if (cudnnGetVersion() != 91002) return 3;
    cudnnHandle_t handle;
    cudnnTensorDescriptor_t input,output;
    cudnnFilterDescriptor_t weights;
    cudnnConvolutionDescriptor_t conv;
    GPU(cudnnCreate(&handle));
    GPU(cudnnCreateTensorDescriptor(&input));
    GPU(cudnnCreateTensorDescriptor(&output));
    GPU(cudnnCreateFilterDescriptor(&weights));
    GPU(cudnnCreateConvolutionDescriptor(&conv));
    GPU(cudnnSetTensor4dDescriptor(input,CUDNN_TENSOR_NCHW,CUDNN_DATA_FLOAT,1,1,16,16));
    GPU(cudnnSetTensor4dDescriptor(output,CUDNN_TENSOR_NCHW,CUDNN_DATA_FLOAT,1,1,14,14));
    GPU(cudnnSetFilter4dDescriptor(weights,CUDNN_DATA_FLOAT,CUDNN_TENSOR_NCHW,1,1,3,3));
    GPU(cudnnSetConvolution2dDescriptor(conv,0,0,1,1,1,1,CUDNN_CROSS_CORRELATION,CUDNN_DATA_FLOAT));
    std::vector<float> ones(256,1.f);
    GPU(cudaMemcpy(dx,ones.data(),256*4,cudaMemcpyHostToDevice));
    GPU(cudaMemcpy(dw,ones.data(),9*4,cudaMemcpyHostToDevice));
    GPU(cudnnConvolutionForward(handle,&one,input,dx,weights,dw,conv,
          CUDNN_CONVOLUTION_FWD_ALGO_IMPLICIT_GEMM,nullptr,0,&zero,output,dy));
    GPU(cudaMemcpy(y.data(),dy,196*4,cudaMemcpyDeviceToHost));
    for (int i=0;i<196;i++) if (y[i]!=9.f) return 4;
    GPU(cudnnDestroyTensorDescriptor(input));
    GPU(cudnnDestroyTensorDescriptor(output));
    GPU(cudnnDestroyFilterDescriptor(weights));
    GPU(cudnnDestroyConvolutionDescriptor(conv));
    GPU(cudnnDestroy(handle));
    puts("cuDNN 9.10.2 convolution verified");
    for (float *p : {dx,dw,dv,dy,hidden}) GPU(cudaFree(p));
    printf("CUDA 12.8 cuBLAS + ReLU inference passed on %s (%d predictions)\n",pci,batch*128);
}
