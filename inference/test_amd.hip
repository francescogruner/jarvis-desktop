// Check the fast paths against the simple HIP operators using
// exactly representable integer inputs, so activation rounding is not in the comparison.
#include "amd_ops.hpp"
#include <cstdio>
#include <vector>
#include <random>
#include <type_traits>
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
// Compare each possible acceptance length with the direct recurrent update.
static void testDelta(){
    constexpr int size=A*128,base=12*N,words=5*STRIDE;
    std::mt19937 rnd(382);
    std::vector<float> sample(size),a(size),b(size);
    for(auto &v:sample)v=float(int(rnd()%2001)-1000)/11003.f;
    float *state,*direct,*save,*qkv,*params,*out;
    HIP(hipMalloc(&state,(base+size)*sizeof(float)));
    HIP(hipMalloc(&direct,size*sizeof(float)));
    HIP(hipMalloc(&save,5*SAVE*sizeof(float)));
    HIP(hipMalloc(&qkv,words*sizeof(float)));
    HIP(hipMalloc(&params,words*sizeof(float)));
    HIP(hipMalloc(&out,words*sizeof(float)));
    HIP(hipMemcpy(qkv,sample.data(),words*sizeof(float),hipMemcpyHostToDevice));
    HIP(hipMemcpy(params,sample.data()+words,words*sizeof(float),hipMemcpyHostToDevice));
    HIP(hipMemcpy(state+base,sample.data(),size*sizeof(float),hipMemcpyHostToDevice));
    HIP(hipMemset(save,0,5*SAVE*sizeof(float)));
    delta<<<A/4,128>>>(state+base,qkv,params,out,5,save+base);
    HIP(hipMemcpy(a.data(),state+base,size*sizeof(float),hipMemcpyDeviceToHost));
    if(a!=sample)throw std::runtime_error("speculation modified the live state");
    for(int used=1;used<=5;used++){
        HIP(hipMemcpy(direct,sample.data(),size*sizeof(float),hipMemcpyHostToDevice));
        HIP(hipMemcpy(state+base,direct,size*sizeof(float),hipMemcpyDeviceToDevice));
        delta<<<A/4,128>>>(direct,qkv,params,out,used,nullptr);
        commitDelta<<<dim3(size/256,1),256>>>(state,save,used,used<5);
        HIP(hipGetLastError());
        HIP(hipMemcpy(a.data(),direct,size*sizeof(float),hipMemcpyDeviceToHost));
        HIP(hipMemcpy(b.data(),state+base,size*sizeof(float),hipMemcpyDeviceToHost));
        if(std::memcmp(a.data(),b.data(),size*sizeof(float)))throw std::runtime_error("delta commit mismatch");
    }
    HIP(hipFree(state)); HIP(hipFree(direct)); HIP(hipFree(save));
    HIP(hipFree(qkv)); HIP(hipFree(params)); HIP(hipFree(out));
    puts("delta state bitwise match for 1..5 committed positions");
}
// Overlap at different ranks, including the last expert, odd and even
// repetition counts and singletons. Compare every output slot with scalar routing.
static void testRoutes(){
    constexpr int positions=5,n=positions*STRIDE;
    std::mt19937 rnd(2048);
    Routes rt[positions]{}, *routes;
    for(int p=0;p<positions;p++){
        for(int k=0;k<8;k++)
            rt[p].index[(k+3*p)%8]=k==0?255:k<=p+1?k:8+p*8+k;
    }
    int *pairs;
    Quant *q;
    float *x,*direct,*packed;
    Byte *weights,*shared;
    HIP(hipMalloc(&routes,sizeof(rt)));
    HIP(hipMemcpy(routes,rt,sizeof(rt),hipMemcpyHostToDevice));
    HIP(hipMalloc(&pairs,positions*8*sizeof(int)));
    HIP(hipMalloc(&q,positions*8*sizeof(Quant)));
    HIP(hipMalloc(&x,n*sizeof(float)));
    HIP(hipMalloc(&direct,n*sizeof(float))); HIP(hipMalloc(&packed,n*sizeof(float)));
    HIP(hipMalloc(&weights,bytes<Q8>(256*512*H)));
    HIP(hipMalloc(&shared,bytes<Q8>(512*H)));
    // 0x1414 is a finite half scale, with nonzero signed weights.
    HIP(hipMemset(weights,0x14,bytes<Q8>(256*512*H)));
    HIP(hipMemset(shared,0x14,bytes<Q8>(512*H)));
    std::vector<float> values(n),a(n),b(n);
    for(auto &v:values)v=float(int(rnd()%2001)-1000)/81.f;
    HIP(hipMemcpy(x,values.data(),n*sizeof(float),hipMemcpyHostToDevice));
    for(int count=2;count<=positions;count++){
        pairRoutes<<<1,256>>>(routes,pairs,count);
        for(bool down:{false,true}){
            HIP(hipMemset(direct,0,n*sizeof(float)));
            HIP(hipMemset(packed,0,n*sizeof(float)));
            if(down)quantRoutes<<<dim3(8,1,count),128>>>(q,x);
            else quant8<<<dim3(4,1,count),128>>>(q,x);
            dim3 grid((down?H:512)/4,9,count);
            auto compare=[&](auto kind){
                constexpr bool D=decltype(kind)::value;
                experts<Q8,D><<<grid,128>>>(weights,weights,shared,shared,x,direct,routes,q);
                experts<Q8,D,Q8,true><<<grid,128>>>(weights,weights,shared,shared,x,packed,routes,q,pairs);
            };
            if(down)compare(std::true_type{});else compare(std::false_type{});
            HIP(hipGetLastError());
            HIP(hipMemcpy(a.data(),direct,n*sizeof(float),hipMemcpyDeviceToHost));
            HIP(hipMemcpy(b.data(),packed,n*sizeof(float),hipMemcpyDeviceToHost));
            if(std::memcmp(a.data(),b.data(),n*sizeof(float)))throw std::runtime_error("expert pair mismatch");
        }
    }
    HIP(hipFree(x)); HIP(hipFree(direct)); HIP(hipFree(packed)); HIP(hipFree(weights));
    HIP(hipFree(shared)); HIP(hipFree(q)); HIP(hipFree(routes)); HIP(hipFree(pairs));
    puts("expert pairs bitwise match for 2..5 positions");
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
        testDelta();
        testRoutes();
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
