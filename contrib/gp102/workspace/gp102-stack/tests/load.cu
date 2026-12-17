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
#include <chrono>
#include <charconv>
static_assert(CUDART_VERSION == 12060 || CUDART_VERSION == 12080);
constexpr int side=3072, capacity=side*side;
constexpr int batch=16, channels=128, width=64;
struct Lane {
    cudaStream_t stream;
    cublasHandle_t blas;
    cudnnHandle_t dnn;
    float *a,*b,*out;
    int *error,*host;
};

__global__ void fill(float *a,float *b,float scale) {
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    a[i]=scale;
    b[i]=1;
}
__global__ void verify(float *out,int n,float expected,int *error) {
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    if (i<n && out[i]!=expected) atomicExch(error,1);
}

bool valid(const char *arg,int &value,int limit) {
    auto end=arg+strlen(arg);
    auto r=std::from_chars(arg,end,value);
    return r.ec==std::errc{} && r.ptr==end && value>=1 && value<=limit;
}
int main(int argc, char **argv) {
    // Refuse execution outside the private nvdriver namespace.
    struct stat node;
    char expected[64];
    if (argc != 4 || stat("/dev/nvidia0", &node) || !S_ISCHR(node.st_mode)) return 2;
    snprintf(expected,sizeof expected,"%x:%x",major(node.st_rdev),minor(node.st_rdev));
    if (strcmp(argv[1],expected)) return 2;
    if (!getuid() || access("/dev/nvidia1", F_OK) == 0 ||
        access("/dev/nvidia-rs-rmapi-gpu0", F_OK) == 0) return 2;
    int seconds,parallel;
    if (!valid(argv[2],seconds,600) || seconds<5 || !valid(argv[3],parallel,4)) return 2;
    int count, runtime;
    char pci[32] = {};
    GPU(cudaGetDeviceCount(&count));
    if (count != 1) return 2;
    GPU(cudaDeviceGetPCIBusId(pci, sizeof pci, 0));
    GPU(cudaRuntimeGetVersion(&runtime));
    if (strcmp(pci, "0000:05:00.0") || runtime != CUDART_VERSION) return 2;
    if (cudnnGetVersion() != (runtime==12060 ? 90501 : 91002)) return 3;
    cudnnTensorDescriptor_t input,output;
    cudnnFilterDescriptor_t weights;
    cudnnConvolutionDescriptor_t conv;
    GPU(cudnnCreateTensorDescriptor(&input));
    GPU(cudnnCreateTensorDescriptor(&output));
    GPU(cudnnCreateFilterDescriptor(&weights));
    GPU(cudnnCreateConvolutionDescriptor(&conv));
    GPU(cudnnSetTensor4dDescriptor(input,CUDNN_TENSOR_NCHW,CUDNN_DATA_FLOAT,batch,channels,width,width));
    GPU(cudnnSetTensor4dDescriptor(output,CUDNN_TENSOR_NCHW,CUDNN_DATA_FLOAT,batch,channels,width-2,width-2));
    GPU(cudnnSetFilter4dDescriptor(weights,CUDNN_DATA_FLOAT,CUDNN_TENSOR_NCHW,channels,channels,3,3));
    GPU(cudnnSetConvolution2dDescriptor(conv,0,0,1,1,1,1,CUDNN_CROSS_CORRELATION,CUDNN_DATA_FLOAT));
    std::vector<Lane> lanes(parallel);
    int scale=0;
    for (auto &l: lanes) {
        GPU(cudaStreamCreateWithFlags(&l.stream,cudaStreamNonBlocking));
        GPU(cublasCreate(&l.blas));
        GPU(cublasSetStream(l.blas,l.stream));
        GPU(cudnnCreate(&l.dnn));
        GPU(cudnnSetStream(l.dnn,l.stream));
        GPU(cudaMalloc(&l.a,capacity*sizeof(float)));
        GPU(cudaMalloc(&l.b,capacity*sizeof(float)));
        GPU(cudaMalloc(&l.out,capacity*sizeof(float)));
        GPU(cudaMalloc(&l.error,sizeof(int)));
        GPU(cudaMallocHost(&l.host,sizeof(int)));
        ++scale;
        fill<<<capacity/256,256,0,l.stream>>>(l.a,l.b,scale);
        GPU(cudaGetLastError());
    }
    using Clock=std::chrono::steady_clock;
    const float zero=0;
    for (bool convolution: {false,true}) {
        const char *name=convolution ? "cuDNN" : "SGEMM";
        int n=convolution ? batch*channels*(width-2)*(width-2) : capacity;
        Clock::time_point start;
        int next=5;
        for (long round=0;;++round) {
            for (int i=0;i<parallel;++i) {
                auto &l=lanes[i];
                // Alternating signs expose stale results. All sums are exact integers.
                float alpha=round%2 ? -1 : 1;
                float expected=alpha*(i+1)*(convolution ? channels*9 : side);
                GPU(cudaMemsetAsync(l.error,0,sizeof(int),l.stream));
                if (convolution) {
                    GPU(cudnnConvolutionForward(l.dnn,&alpha,input,l.a,weights,l.b,conv,
                        CUDNN_CONVOLUTION_FWD_ALGO_IMPLICIT_GEMM,nullptr,0,&zero,output,l.out));
                } else {
                    GPU(cublasSgemm(l.blas,CUBLAS_OP_N,CUBLAS_OP_N,side,side,side,
                        &alpha,l.a,side,l.b,side,&zero,l.out,side));
                }
                verify<<<(n+255)/256,256,0,l.stream>>>(l.out,n,expected,l.error);
                GPU(cudaGetLastError());
                GPU(cudaMemcpyAsync(l.host,l.error,sizeof(int),cudaMemcpyDeviceToHost,l.stream));
            }
            for (auto &l: lanes) GPU(cudaStreamSynchronize(l.stream));
            for (int i=0;i<parallel;++i) if (*lanes[i].host) {
                fprintf(stderr,"%s mismatch stream=%d round=%ld\n",name,i,round);
                return 4;
            }
            if (!round) start=Clock::now();
            double elapsed=std::chrono::duration<double>(Clock::now()-start).count();
            if (!round || elapsed>=next || elapsed>=seconds) {
                printf("%s streams=%d seconds=%.3f verified_calls=%ld\n",name,parallel,elapsed,round*parallel);
                fflush(stdout);
                next=int(elapsed)+5;
            }
            if (elapsed>=seconds) break;
        }
    }
    for (auto &l: lanes) {
        GPU(cublasDestroy(l.blas));
        GPU(cudnnDestroy(l.dnn));
        for (auto p: {l.a,l.b,l.out}) GPU(cudaFree(p));
        GPU(cudaFree(l.error));
        GPU(cudaFreeHost(l.host));
        GPU(cudaStreamDestroy(l.stream));
    }
    GPU(cudnnDestroyTensorDescriptor(input));
    GPU(cudnnDestroyTensorDescriptor(output));
    GPU(cudnnDestroyFilterDescriptor(weights));
    GPU(cudnnDestroyConvolutionDescriptor(conv));
}
