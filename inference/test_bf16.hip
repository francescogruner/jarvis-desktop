// Compare the GGUF BF16 decoder with a CPU oracle. The optional local file
// contains BF16 rows only. Neither the file nor the model is distributed.
#include "amd_ops.hpp"
#include <cstdio>
#include <cstring>
#include <vector>
#include <fstream>
#include <random>

namespace rdna {
static float reference(uint16_t word) {
    uint32_t bits=uint32_t(word)<<16;
    float value;
    std::memcpy(&value,&bits,sizeof(value));
    return value;
}
static void verify(float x,float y,float tol=0){
    if(!std::isfinite(x)||!std::isfinite(y)||std::abs(x-y)>tol)
        throw std::runtime_error("BF16 mismatch");
}
template<typename T> static T *alloc(size_t count){
    T *p=nullptr;HIP(hipMalloc(&p,count*sizeof(T)));return p;
}
static void run(const char *file){
    constexpr int rows=128, size=rows*H, count=2*size+H+4*N;
    std::vector<uint16_t> data(count);
    if(file){
        std::ifstream input(file,std::ios::binary);
        if(!input.read(reinterpret_cast<char*>(data.data()),2*count)||input.peek()!=EOF)
            throw std::runtime_error("unexpected sample size");
    }else{
        std::mt19937 rnd(73);
        for(auto &x:data)x=uint16_t(0x3980+(rnd()%1100)+((rnd()&1)<<15));
    }
    auto words=alloc<uint16_t>(count);
    HIP(hipMemcpy(words,data.data(),count*2,hipMemcpyHostToDevice));
    auto step=alloc<Step>(1);
    Step s{};
    s.id=73;
    std::memcpy(s.ple,data.data()+size,2*H);
    HIP(hipMemcpy(step,&s,sizeof(s),hipMemcpyHostToDevice));
    auto h=alloc<float>(N),e=alloc<float>(H),history=alloc<float>(9*N);
    auto values=alloc<float>(N),out=alloc<float>(rows);
    HIP(hipMemset(history,0,9*N*sizeof(float)));
    HIP(hipMemset(values,0,N*sizeof(float)));
    embed<BF16,BF16><<<8,256>>>(reinterpret_cast<Byte*>(words),step,h,e);
    std::vector<float> state(N),vec(H),actual(rows);
    HIP(hipMemcpy(state.data(),h,4*N,hipMemcpyDeviceToHost));
    HIP(hipMemcpy(vec.data(),e,4*H,hipMemcpyDeviceToHost));
    for(int i=0;i<N;i++)verify(state[i],reference(data[s.id*H+i%H]));
    for(int i=0;i<H;i++)verify(vec[i],reference(data[size+i]));
    pleConv<BF16><<<32,256>>>(h,values,h,history,words+size+H,step,1,nullptr);
    auto proj=words+size+H+4*N;
    gemv<BF16><<<rows/4,128>>>(reinterpret_cast<Byte*>(proj),e,out,H,rows);
    HIP(hipGetLastError());
    HIP(hipMemcpy(actual.data(),out,4*rows,hipMemcpyDeviceToHost));
    HIP(hipMemcpy(state.data(),h,4*N,hipMemcpyDeviceToHost));
    for(int i=0;i<N;i++){
        float x=reference(data[s.id*H+i%H]);
        float r=reference(data[size+H+4*i+3])*x;
        verify(state[i],x+r/(1.f+std::exp(-r)),1e-6f);
    }
    double max_err=0;
    for(int r=0;r<rows;r++){
        double sum=0;
        for(int i=0;i<H;i++)sum+=double(vec[i])*reference(data[size+H+4*N+r*H+i]);
        double err=std::abs(sum-actual[r]);
        if(!std::isfinite(err)||err>2e-5*(1+std::abs(sum)))
            throw std::runtime_error("BF16 projection mismatch");
        if(err>max_err)max_err=err;
    }
    std::printf("BF16 %s: embedding, PLE, convolution and %d projections OK, max_abs=%.9g\n",
                file?"sample":"synthetic",rows,max_err);
    HIP(hipFree(words));HIP(hipFree(step));HIP(hipFree(h));HIP(hipFree(e));
    HIP(hipFree(history));HIP(hipFree(values));HIP(hipFree(out));
}
}
int main(int argc,char **argv){
    try{rdna::run(argc>1?argv[1]:nullptr);}
    catch(const std::exception& e){std::fprintf(stderr,"%s\n",e.what());return 2;}
}
