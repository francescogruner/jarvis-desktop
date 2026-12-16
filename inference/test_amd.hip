// Check the fast paths against the simple HIP operators using
// exactly representable integer inputs, so activation rounding is not in the comparison.
#include "amd_ops.hpp"
#include <cstdio>
#include <vector>
#include <random>
#include <algorithm>
#include <cstring>

namespace rdna {
constexpr int TEST_ROWS=128;

template<int T>
__global__ void oracle(const Byte *w,const float *x,const Quant *q,float *res,int n){
    int row=blockIdx.x;
    const Byte *r=w+row*bytes<T>(n);
    float a=dot<T>(r,x,n),b=kprod<T>(r,q,n);
    if(!threadIdx.x){
        res[row]=a;
        res[TEST_ROWS+row]=b;
    }
}
static void check(float* dst,int t,int n){
    std::vector<float> h(2*TEST_ROWS);
    HIP(hipMemcpy(h.data(),dst,h.size()*sizeof(float),hipMemcpyDeviceToHost));
    float diff=0;
    for(int r=0;r<TEST_ROWS;r++){
        float err=std::abs(h[r]-h[r+TEST_ROWS]);
        if(!std::isfinite(err)||err>0.01f)throw std::runtime_error("packed dot mismatch");
        diff=std::max(diff,err);
    }
    printf("type=%d n=%d rows=%d max_abs=%g\n",t,n,TEST_ROWS,diff);
}
// Distinct activations for neighboring prompt positions, sharing one weight tile.
template<int W=4> static void testTile(Byte *repacked){
    constexpr int positions=W==4?BLOCK:W;
    std::mt19937 rnd(580);
    std::vector<float> input(STRIDE*BLOCK),a(TEST_ROWS),b(TEST_ROWS);
    for(auto &v:input)v=(float(int(rnd()%2001)-1000))/83.f;
    float *x=nullptr,*direct=nullptr,*tiled=nullptr;
    Quant *q=nullptr;
    size_t size=input.size()*sizeof(float);
    HIP(hipMalloc(&x,size)); HIP(hipMalloc(&direct,size)); HIP(hipMalloc(&tiled,size));
    HIP(hipMalloc(&q,sizeof(Quant)*8*BLOCK));
    HIP(hipMemcpy(x,input.data(),size,hipMemcpyHostToDevice));
    quant8<<<dim3(H/512,1,positions),128>>>(q,x);
    mat8<H,true><<<dim3(TEST_ROWS/4,1,positions),128>>>(repacked,x,q,direct,TEST_ROWS);
    fourQ8<H,W><<<dim3(TEST_ROWS/4,1,positions/W),128>>>(repacked,q,tiled,TEST_ROWS);
    HIP(hipGetLastError());
    for(int i=0;i<positions;i++){
        HIP(hipMemcpy(a.data(),direct+STRIDE*i,TEST_ROWS*sizeof(float),hipMemcpyDeviceToHost));
        HIP(hipMemcpy(b.data(),tiled+STRIDE*i,TEST_ROWS*sizeof(float),hipMemcpyDeviceToHost));
        for(int j=0;j<TEST_ROWS;j++)if(!std::isfinite(a[j])||a[j]!=b[j])
            throw std::runtime_error("tiled Q8 mismatch");
    }
    HIP(hipFree(x)); HIP(hipFree(direct)); HIP(hipFree(tiled)); HIP(hipFree(q));
    printf("tiled Q8 matches %d positions x %d rows\n",positions,TEST_ROWS);
}
template<int IN> __global__ void checkExpert(const Byte *w,const Quant *q,float *res,int start){
    int row=blockIdx.x;
    float v=expert8<IN>(w,row+start,q);
    if(!threadIdx.x)res[TEST_ROWS+row]=v;
}
// Put the last expert's last rows at their real offsets, including the scale
// prefix for all 256 experts. The other rows are never read.
template<int IN> void testExpert(Byte *repacked,const Quant *q,float *res){
    constexpr int n=256*512*H,items=TEST_ROWS*IN,start=(n-items)/IN;
    Byte* full=nullptr;
    HIP(hipMalloc(&full,bytes<Q8>(n)));
    HIP(hipMemcpy(full+(n-items)/16,repacked,items/16,hipMemcpyDeviceToDevice));
    HIP(hipMemcpy(full+n/16+n-items,repacked+items/16,items,hipMemcpyDeviceToDevice));
    checkExpert<IN><<<TEST_ROWS,32>>>(full,q,res,start);
    HIP(hipGetLastError());
    check(res,Q8,IN);
    HIP(hipFree(full));
}
template<int T> void run(int n,float* dst,const float* x,Quant *q,Byte *gpu,Byte *temp) {
    std::mt19937 rnd(704+T);
    std::vector<Byte>w(TEST_ROWS*bytes<T>(n));
    for(auto &b:w)b=rnd()&255;
    // Half-precision scales are binary fractions. Vary signs and exponents.
    for(size_t i=0;i<w.size();i+=bytes<T>(T==Q8?32:256)){
        uint16_t scale=uint16_t(0x1400+((rnd()&3)<<10)+((rnd()&1)<<15));
        std::memcpy(&w[i+(T==Q6K?208:0)],&scale,2);
        if(T==Q4K||T==Q5K)std::memcpy(&w[i+2],&scale,2);
    }
    HIP(hipMemcpy(gpu,w.data(),w.size(),hipMemcpyHostToDevice));
    quant8<<<n/512,128>>>(q,x);
    if constexpr(T==Q8){
        int groups=n*TEST_ROWS/32;
        repack8<<<groups/16,256>>>(reinterpret_cast<uint16_t*>(gpu),reinterpret_cast<uint16_t*>(temp),groups,groups);
        gemv<Q8><<<TEST_ROWS/4,128>>>(gpu,x,dst,n,TEST_ROWS);
        if(n==H){
            testExpert<H>(temp,q,dst);
            mat8<H,true><<<TEST_ROWS/4,128>>>(temp,x,q,dst+TEST_ROWS,TEST_ROWS);
        }else testExpert<512>(temp,q,dst);
    }else{
        oracle<T><<<TEST_ROWS,32>>>(gpu,x,q,dst,n);
    }
    HIP(hipGetLastError());
    check(dst,T,n);
}
}
int main() {
    using namespace rdna;
    try{
        std::vector<float> src(H);
        for(int i=0;i<H;i++)src[i]=i%32==0?127.f:float((i*73+39)%255-127);
        float *x=nullptr,*dst=nullptr;
        Quant* q=nullptr;
        Byte *gpu=nullptr,*temp=nullptr;
        HIP(hipMalloc(&x,H*sizeof(float)));
        HIP(hipMemcpy(x,src.data(),H*sizeof(float),hipMemcpyHostToDevice));
        HIP(hipMalloc(&dst,2*TEST_ROWS*sizeof(float)));
        HIP(hipMalloc(&q,sizeof(Quant)));
        HIP(hipMalloc(&gpu,TEST_ROWS*bytes<Q8>(H)));
        HIP(hipMalloc(&temp,TEST_ROWS*bytes<Q8>(H)));
        run<Q8>(512,dst,x,q,gpu,temp);
        run<Q8>(H,dst,x,q,gpu,temp);
        testTile<2>(temp);
        testTile<3>(temp);
        testTile<4>(temp);
        testTile<5>(temp);
        run<Q4K>(H,dst,x,q,gpu,temp);
        run<Q5K>(H,dst,x,q,gpu,temp);
        run<Q5K>(512,dst,x,q,gpu,temp);
        run<Q6K>(512,dst,x,q,gpu,temp);
        run<IQXS>(H,dst,x,q,gpu,temp);
        HIP(hipFree(x));HIP(hipFree(dst));HIP(hipFree(q));HIP(hipFree(gpu));HIP(hipFree(temp));
    } catch(const std::exception& e){std::fprintf(stderr,"%s\n",e.what());return 2;}
}
