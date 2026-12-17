// Standalone HIP decoder for the Qwen4 35B-A3B Q4, Q8 and BF16 tensor layouts.
// gfx1151 uses wave32. No calls to another inference engine.
#pragma once
#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>
using Byte = unsigned char;
#define DEV __device__ __forceinline__
#define HIP(call) do { hipError_t err_ = (call); if(err_!=hipSuccess) throw std::runtime_error(std::string(#call)+" "+hipGetErrorString(err_)); } while(0)
namespace rdna {
enum { F32=0, F16=1, Q8=8, Q4K=12, Q5K=13, Q6K=14, IQNL=20, IQXS=23, BF16=30 };
constexpr int H=2048, N=4*H, A=4096, V=248320, MAXCTX=1024;
constexpr int REC=9*N+30*(A*128+3*N);
// A speculative position stores convolution histories and the factors of
// each rank-one state update. All factors stay in the original FP32 format.
constexpr int FACTORS=A+H+32, LAYER_SAVE=3*N+FACTORS, SAVE=9*N+30*LAYER_SAVE;
// Scratch stride for neighboring positions in a single prompt.
constexpr int STRIDE=9*H, BLOCK=16;
struct Step { int pos,id; Byte ple[16*256]; };
struct Pick { float score; int id; };
struct Quant { alignas(16) int data[N/4]; float scale[N/32]; };
struct Routes { int index[8]; float coeff[8]; };
__device__ __constant__ int8_t levels[16]={-127,-104,-83,-65,-49,-35,-22,-10,1,13,25,38,53,69,89,113};

DEV float halfval(const Byte* src) {return __half2float(*reinterpret_cast<const __half*>(src));}
DEV float sig(float x) {return 1.f/(1.f+expf(-x));}
DEV float swish(float x) {return x*sig(x);}
DEV float sum32(float x) {
    #pragma unroll
    for(int i=16;i;i/=2)x+=__shfl_xor(x,i,32);
    return x;
}
DEV bool better(float x,int i,float y,int j) {
    return x>y || (x==y && i<j);
}
DEV Pick best32(Pick a) {
    #pragma unroll
    for(int i=16;i;i/=2) {
        float v=__shfl_xor(a.score,i,32);
        int k=__shfl_xor(a.id,i,32);
        if(better(v,k,a.score,a.id))a={v,k};
    }
    return a;
}
template<int B> DEV float reduce(float x){
    __shared__ float buf[B/32];
    int i=threadIdx.x;
    x=sum32(x);
    __syncthreads();
    if(!(i&31))buf[i>>5]=x;
    __syncthreads();
    return sum32((i&31)<B/32 ? buf[i&31] : 0.f);
}
template<int T> __host__ __device__ constexpr int bytes(int n) {
    if constexpr(T==F32)return 4*n;
    if constexpr(T==BF16)return 2*n;
    if constexpr(T==Q8)return n/32*34;
    if constexpr(T==Q4K)return n/256*144;
    if constexpr(T==Q5K)return n/256*176;
    if constexpr(T==Q6K)return n/256*210;
    if constexpr(T==IQXS)return n/256*136;
    return n/32*18;
}
template<int T> DEV float unpack(const Byte* row,int j) {
    if constexpr(T==F32)return reinterpret_cast<const float*>(row)[j];
    if constexpr(T==BF16)return __uint_as_float(unsigned(reinterpret_cast<const uint16_t*>(row)[j])<<16);
    if constexpr(T==Q8) {
        auto b=row+34*(j/32);
        return halfval(b)*float(static_cast<int8_t>(b[2+(j&31)]));
    }
    if constexpr(T==IQNL) {
        auto b=row+18*(j/32);
        return halfval(b)*levels[(b[2+(j&15)]>>((j&16)/4))&15];
    }
    const Byte *b=row+(j>>8)*bytes<T>(256);
    int slot=(j>>5)&7,lane=j&31;
    if constexpr(T==IQXS){
        int q=(b[8+slot*16+(j&15)]>>((j&16)/4))&15;
        int low=(b[4+slot/2]>>((slot%2)*4))&15;
        int high=(*reinterpret_cast<const uint16_t*>(b+2)>>(slot*2))&3;
        return halfval(b)*float(((high<<4)+low-32)*levels[q]);
    }
    if constexpr(T==Q6K){
        int base=(j>>7)&1,part=slot&3;
        int low=(b[base*64+(part&1)*32+lane]>>((part>>1)*4))&15;
        int hi=(b[128+base*32+lane]>>(2*part))&3;
        return halfval(b+208)*float(static_cast<int8_t>(b[192+((j>>4)&15)]))*(low+hi*16-32);
    }
    const Byte *s=b+4;
    int a=slot<4?s[slot]&63:(s[slot+4]&15)+((s[slot-4]>>6)<<4);
    int z=slot<4?s[slot+4]&63:(s[slot+4]>>4)+((s[slot]>>6)<<4);
    int q=(b[(T==Q5K?48:16)+(slot>>1)*32+lane]>>((slot&1)*4))&15;
    if constexpr(T==Q5K) q+=((b[16+lane]>>slot)&1)*16;
    return halfval(b)*float(a*q)-halfval(b+2)*float(z);
}
template<int T> DEV float dot(const Byte* w,const float* x,int n) {
    int l=threadIdx.x&31;
    float s=0;
    for(int j=l;j<n;j+=32)s=fmaf(unpack<T>(w,j),x[j],s);
    return sum32(s);
}
template<int T> __global__ void gemv(const Byte* w,const float* x,float* y,int n,int rows) {
    x+=blockIdx.z*STRIDE; y+=blockIdx.z*STRIDE;
    int r=blockIdx.x*4+threadIdx.x/32;
    if(r>=rows)return;
    float v=dot<T>(w+size_t(r)*bytes<T>(n),x,n);
    if(!(threadIdx.x&31))y[r]=v;
}
__global__ void select8(const float* logits,Routes* routes){
    logits+=blockIdx.z*STRIDE; routes+=blockIdx.z;
    int i=threadIdx.x;
    float v=logits[i];
    __shared__ Pick tops[8];
    float den=0.f,base=0.f;
    for(int k=0;k<8;k++){
        Pick best=best32({v,i});
        if(!(i&31))tops[i>>5]=best;
        __syncthreads();
        Pick p=(i&31)<8?tops[i&31]:Pick{-INFINITY,999};
        p=best32(p);
        __syncthreads();
        if(p.id==i)v=-INFINITY;
        if(!k)base=p.score;
        if(!i){
            routes->index[k]=p.id;
            routes->coeff[k]=expf(p.score-base);
            den+=routes->coeff[k];
        }
    }
    if(!i)for(int k=0;k<8;k++)routes->coeff[k]/=den;
}
__global__ void combineExperts(float* h,const float* y,const Routes* rt,const float *shared,const float *inject){
    h+=blockIdx.z*STRIDE; y+=blockIdx.z*STRIDE; rt+=blockIdx.z; shared+=blockIdx.z*STRIDE; inject+=blockIdx.z*STRIDE;
    int i=blockDim.x*blockIdx.x+threadIdx.x;
    float v=y[8*H+i]*sig(shared[0]);
    #pragma unroll
    for(int k=0;k<8;k++)v=fmaf(y[k*H+i],rt->coeff[k],v);
    for(int k=0;k<4;k++)h[k*H+i]+=2*sig(inject[k])*v;
}
template<int EMB,int PLE> __global__ void embed(const Byte *words,const Step *p,float *h,float *e) {
    p+=blockIdx.z; h+=blockIdx.z*STRIDE; e+=blockIdx.z*STRIDE;
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    auto row=words+size_t(p->id)*bytes<EMB>(H);
    float v=unpack<EMB>(row,i);
    e[i]=unpack<PLE>(p->ple,i);
    for(int k=0;k<4;k++)h[k*H+i]=v;
}
// Fuse the INT8 activation pack into its producer. One wave covers a
// complete group of 32 contiguous values, with the same scale as quant8.
DEV void emitQuant(Quant *q,int i,float value){
    float top=fabsf(value);
    #pragma unroll
    for(int s=16;s;s>>=1)top=fmaxf(top,__shfl_xor(top,s,32));
    float mul=top==0.f?0.f:127.f/top;
    reinterpret_cast<Byte*>(q->data)[i]=Byte(__float2int_rn(value*mul));
    if(!(i&31))q->scale[i/32]=top/127.f;
}
template<bool PACK=false> __global__ void norm4(float *out,const float *x,const float *weight,Quant *q=nullptr){
    out+=blockIdx.z*STRIDE; x+=blockIdx.z*STRIDE;
    int t=threadIdx.x,b=blockIdx.x*H+t;
    float ss=0;
    for(int j=b;j<b+H;j+=256)ss+=x[j]*x[j];
    float r=rsqrtf(reduce<256>(ss)/H+1e-6f);
    for(int j=b;j<b+H;j+=256){
        float v=x[j]*r*weight[j];
        out[j]=v;
        if constexpr(PACK)emitQuant(q+blockIdx.z*8,j,v);
    }
}
__global__ void hcLow(float* x){
    x+=blockIdx.z*STRIDE;
    int i=threadIdx.x;
    float a=x[i]*.25f;
    x[i]=i<256?swish(a):a;
}
template<bool PACK=false> __global__ void mix(float* out,const float* x,const float* gates,Quant *q=nullptr){
    out+=blockIdx.z*STRIDE; x+=blockIdx.z*STRIDE; gates+=blockIdx.z*STRIDE;
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    float a=0;
    for(int j=i;j<N;j+=H)a+=x[j]*sig(gates[j]);
    out[i]=a*.25f;
    if constexpr(PACK)emitQuant(q+blockIdx.z*8,i,a*.25f);
}
__global__ void inject4(float *h,const float* y,const float* inject){
    h+=blockIdx.z*STRIDE; y+=blockIdx.z*STRIDE; inject+=blockIdx.z*STRIDE;
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    for(int j=0;j<4;j++)h[j*H+i]+=2*sig(inject[j])*y[i];
}
__global__ void pleValue(float* v,const float* k,const float* q,const float* val) {
    v+=blockIdx.z*STRIDE; k+=blockIdx.z*STRIDE; q+=blockIdx.z*STRIDE; val+=blockIdx.z*STRIDE;
    int i=blockIdx.x*H+threadIdx.x;
    float a=0;
    for(int j=i;j<i+H;j+=256)a+=k[j]*q[j];
    a=reduce<256>(a)*rsqrtf(float(H));
    float g=sig(a==0?0:copysignf(sqrtf(fmaxf(fabsf(a),1e-6f)),a));
    for(int j=i;j<i+H;j+=256)v[j]=val[j%H]*g;
}
template<int TYPE> DEV float convWeight(const uint16_t *w,int i){
    if constexpr(TYPE==BF16)return __uint_as_float(unsigned(w[i])<<16);
    return __half2float(reinterpret_cast<const __half*>(w)[i]);
}
template<int TYPE> __global__ void pleConv(float* h,const float* v,const float* norm,float* hist,const uint16_t *w,const Step* p,int count,float* save) {
    for(int t=0;t<count;t++){
        int i=blockIdx.x*blockDim.x+threadIdx.x;
        int slot=p->pos%9;
        float x=norm[i],r=convWeight<TYPE>(w,i*4+3)*x;
        for(int j=0;j<3;j++)r+=hist[((slot+3*j)%9)*N+i]*convWeight<TYPE>(w,4*i+j);
        hist[slot*N+i]=x;
        if(save&&t+1<count)for(int j=0;j<9;j++)save[SAVE*t+j*N+i]=hist[j*N+i];
        h[i]+=v[i]+swish(r);
        if(t+1<count){ h+=STRIDE; v+=STRIDE; norm+=STRIDE; p+=1; }
    }
}
// Separate the scales from the signed weights once at load time. Each wave
// can then fetch 512 bytes with aligned vector loads instead of 34-byte strides.
__global__ void repack8(const uint16_t *src, uint16_t *out, int groups, int offset) {
    int t=blockIdx.x*blockDim.x+threadIdx.x;
    if(t>=groups*16)return;
    if((t&15)==0)out[t/16]=src[t/16*17];
    out[offset+t]=src[t/16*17+1+t%16];
}
DEV int qbyte(float f,float s){
    return __float2int_rn(f*s)&255;
}
__global__ void quant8(Quant *tmp,const float* x) {
    tmp+=blockIdx.z*8; x+=blockIdx.z*STRIDE;
    int t=blockIdx.x*128+threadIdx.x;
    float4 v=reinterpret_cast<const float4*>(x)[t];
    float top=fmaxf(fmaxf(fabsf(v.x),fabsf(v.y)),fmaxf(fabsf(v.z),fabsf(v.w)));
    for(int s=4;s;s>>=1)top=fmaxf(top,__shfl_xor(top,s,32));
    float mul=top==0.f?0.f:127.f/top;
    unsigned q=unsigned(qbyte(v.x,mul))|(unsigned(qbyte(v.y,mul))<<8)|
               (unsigned(qbyte(v.z,mul))<<16)|(unsigned(qbyte(v.w,mul))<<24);
    tmp->data[t]=int(q);
    if(!(t&7))tmp->scale[t/8]=top/127.f;
}
DEV int dp(int a,int b,int c){
    return __builtin_amdgcn_sudot4(true,a,true,b,c,false);
}
template<int IN,bool DOT> __global__ void mat8(const Byte *weights,const float* x,
                                               const Quant *q,float *y,int rows){
    x+=blockIdx.z*STRIDE; q+=blockIdx.z*8; y+=blockIdx.z*(rows==V?V:STRIDE);
    int r=blockIdx.x*4+threadIdx.x/32,l=threadIdx.x&31;
    if(r>=rows)return;
    auto d=reinterpret_cast<const __half*>(weights)+size_t(r)*(IN/32);
    auto packed=weights+size_t(rows)*(IN/16)+size_t(r)*IN;
    float total=0;
    if constexpr(DOT) {
        #pragma unroll 4
        for(int j=l;j<IN/16;j+=32){
            int4 a=reinterpret_cast<const int4*>(packed)[j];
            int4 b=reinterpret_cast<const int4*>(q->data)[j];
            int v=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))));
            total+=v*(__half2float(d[j/2])*q->scale[j/2]);
        }
    }else{
        #pragma unroll 4
        for(int j=l;j<IN/4;j+=32){
            int a=reinterpret_cast<const int*>(packed)[j];
            float4 b=reinterpret_cast<const float4*>(x)[j];
            float v=float(int8_t(a))*b.x+float(int8_t(a>>8))*b.y+
                    float(int8_t(a>>16))*b.z+float(a>>24)*b.w;
            total+=v*__half2float(d[j/8]);
        }
    }
    total=sum32(total);
    if(!l)y[r]=total;
}

// Linear attention. Each wave updates a column of the 128x128 delta state.
__global__ void temporal(float* a,float *history,const float *w,const float *ba,
                         const float *decay,const float *bias,float *params,int count,float* save) {
    for(int t=0;t<count;t++){
        int i=blockDim.x*blockIdx.x+threadIdx.x;
        float x0=history[i],x1=history[i+N],x2=history[i+N*2],x3=a[i];
        float u=swish(x0*w[i*4]+x1*w[i*4+1]+x2*w[i*4+2]+x3*w[i*4+3]);
        history[i]=x1;history[i+N]=x2;history[i+N*2]=x3;
        if(save&&t+1<count){
            float *slot=save+SAVE*t;
            slot[i]=x1;slot[N+i]=x2;slot[2*N+i]=x3;
        }
        if(i<A)u/=fmaxf(sqrtf(reduce<128>(u*u)),1e-6f);
        a[i]=u;
        if(i<32){
            params[i]=sig(ba[i]);
            float t=ba[32+i]+bias[i];
            params[32+i]=expf(decay[i]*(fmaxf(0,t)+log1pf(expf(-fabsf(t)))));
        }
        if(t+1<count){ a+=STRIDE; ba+=STRIDE; params+=STRIDE; }
    }
}
__global__ void delta(float *s,const float* a,const float* params,float* out,int count,float* save) {
    int col=blockIdx.x*4+threadIdx.x/32,h=col/128,l=threadIdx.x&31;
    float state[4];
    #pragma unroll
    for(int j=0;j<4;j++)state[j]=s[col*128+j*32+l];
    for(int t=0;t<count;t++){
        const float* q=a+(h%16)*128;
        const float* k=q+H;
        float d=params[h+32];
        float r=0;
        #pragma unroll
        for(int j=0;j<4;j++) {
            state[j]*=d;
            r+=state[j]*k[j*32+l];
        }
        float residual=(a[A+col]-sum32(r))*params[h];
        if(save){
            auto record=save+SAVE*t;
            if(!l)record[col]=residual;
            if(col<16)for(int j=0;j<4;j++)record[A+col*128+j*32+l]=a[H+col*128+j*32+l];
            if(!(col%128)&&!l)record[A+H+h]=d;
        }
        float y=0;
        #pragma unroll
        for(int j=0;j<4;j++) {
            int i=j*32+l;
            float f=fmaf(k[i],residual,state[j]);
            state[j]=f;
            y+=f*q[i];
        }
        y=sum32(y);
        if(!l)out[col]=y*rsqrtf(128.f);
        if(t+1<count){ a+=STRIDE; params+=STRIDE; out+=STRIDE; }
    }
    if(!save)for(int j=0;j<4;j++)s[col*128+j*32+l]=state[j];
}
// Materialize just the accepted prefix once. Each element replays the
// same rounded multiply and FMA as delta, without recomputing dot products.
__global__ void commitDelta(float *state,const float *save,int used,bool restore){
    int layer=blockIdx.y,i=blockIdx.x*blockDim.x+threadIdx.x;
    float *target=state+9*N+layer*(3*N+A*128);
    const float *history=save+9*N+layer*LAYER_SAVE;
    if(restore){
        if(!layer&&i<9*N)state[i]=save[(used-1)*SAVE+i];
        if(i<3*N)target[i]=history[(used-1)*SAVE+i];
    }
    int col=i/128,h=col/128;
    float s=target[3*N+i];
    for(int t=0;t<used;t++){
        const auto *record=history+3*N+t*SAVE;
        float k=record[A+(h%16)*128+i%128];
        s=fmaf(k,record[col],s*record[A+H+h]);
    }
    target[3*N+i]=s;
}
template<bool PACK=false> __global__ void headGate(float *out,const float* z,const float* weight,Quant *q=nullptr) {
    out+=blockIdx.z*STRIDE; z+=blockIdx.z*STRIDE;
    int i=blockIdx.x*128+threadIdx.x;
    float x=out[i];
    float v=x*rsqrtf(reduce<128>(x*x)/128+1e-6f)*weight[threadIdx.x]*sig(z[i]);
    if constexpr(PACK)emitQuant(q+blockIdx.z*8,i,v);
    else out[i]=v;
}
// For the supported short context every causal key is selected. Layer
// indexers are unnecessary when the context fits inside their top-k.
__global__ void rope(float* q,const float* k,const float* v,float* memory,
                     const float* qnorm,const float* knorm,const Step* p) {
    q+=blockIdx.z*STRIDE; k+=blockIdx.z*STRIDE; v+=blockIdx.z*STRIDE; p+=blockIdx.z;
    int i=threadIdx.x,h=blockIdx.x,pos=p->pos;
    bool query=h<16;
    float *dst=query?q+h*512:memory+pos*1024+(h-16)*256;
    int j=(h-16)*256+i;
    float x=query?dst[i]:k[j];
    float w=query?qnorm[i]:knorm[i];
    x=x*w*rsqrtf(reduce<256>(x*x)/256+1e-6f);
    __shared__ float pair[64];
    if(i<64)pair[i]=x;
    __syncthreads();
    if(i<64){
        float phase=pos*powf(1e7f,-float(i%32)/32);
        x=x*cosf(phase)+(i<32?-1.f:1.f)*pair[i^32]*sinf(phase);
    }
    dst[i]=x;
    if(!query)dst[512+i]=v[j];
}
__global__ void scores(const float *q,const float *memory,float *a,const Step *p){
    q+=blockIdx.z*STRIDE; a+=blockIdx.z*STRIDE; p+=blockIdx.z;
    int h=blockIdx.y,t=blockIdx.x*4+threadIdx.x/32,l=threadIdx.x&31;
    if(t>p->pos)return;
    const float* key=memory+t*1024+(h/8)*256;
    float x=0;
    for(int i=l;i<256;i+=32)x+=q[h*512+i]*key[i];
    x=sum32(x);
    if(!l)a[h*MAXCTX+t]=x/16;
}
__global__ void attend(float* out,const float *q,const float* mem,const float *scores,const Step *p){
    out+=blockIdx.z*STRIDE; q+=blockIdx.z*STRIDE; scores+=blockIdx.z*STRIDE; p+=blockIdx.z;
    int h=blockIdx.x,l=threadIdx.x,n=p->pos+1;
    __shared__ float prob[MAXCTX];
    __shared__ float tmp[8];
    float m=-INFINITY;
    for(int j=l;j<n;j+=256)m=fmaxf(m,scores[h*MAXCTX+j]);
    for(int i=16;i;i/=2)m=fmaxf(m,__shfl_xor(m,i,32));
    if(!(l&31))tmp[l/32]=m;
    __syncthreads();
    for(int i=0;i<8;i++)m=fmaxf(m,tmp[i]);
    float den=0;
    for(int j=l;j<n;j+=256){
        float w=expf(scores[h*MAXCTX+j]-m);
        prob[j]=w;den+=w;
    }
    den=reduce<256>(den);
    float v=0;
    for(int t=0;t<n;t++)v+=prob[t]*mem[t*1024+512+(h/8)*256+l];
    out[h*256+l]=v*sig(q[h*512+256+l])/den;
}
__global__ void maxima(const float* logits,Pick* result){
    logits+=blockIdx.z*V;result+=blockIdx.z*256;
    int t=threadIdx.x;
    int start=blockIdx.x*1024;
    Pick r={-INFINITY,V};
    #pragma unroll
    for(int j=0;j<4;j++){
        int id=start+256*j+t;
        if(id<V&&better(logits[id],id,r.score,r.id))r={logits[id],id};
    }
    __shared__ Pick a[8];
    r=best32(r);
    if(!(t&31))a[t>>5]=r;
    __syncthreads();
    if(t<32){
        Pick x=t<8?a[t]:Pick{-INFINITY,V};
        x=best32(x);
        if(!t)result[blockIdx.x]=x;
    }
}
__global__ void winner(Pick* result,int entries=V){
    result+=blockIdx.z*256;
    int t=threadIdx.x;
    __shared__ Pick a[8];
    Pick x=t<(entries+1023)/1024?result[t]:Pick{-INFINITY,V};
    x=best32(x);
    if(!(t&31))a[t>>5]=x;
    __syncthreads();
    if(t<32){
        x=t<8?a[t]:Pick{-INFINITY,V};
        x=best32(x);
        if(!t)result[0]=x;
    }
}
} // namespace rdna

namespace rdna {
// Compute two affine products for every word fetched. Quantized activations
// are shared between the eight routes, with distinct scales every 32 values.
DEV unsigned read4(const Byte* src){
    return *reinterpret_cast<const unsigned*>(src);
}
DEV int nonlinear(unsigned word) {
    unsigned v=0;
    #pragma unroll
    for(int k=0;k<4;k++)v|=unsigned(uint8_t(levels[(word>>(k*8))&15]))<<(k*8);
    return int(v);
}
template<int T> DEV float kprod(const Byte* __restrict__ row,const Quant* __restrict__ x,int n){
    int lane=threadIdx.x&31;
    const unsigned ones=0x01010101u,mask=0x0f0f0f0fu;
    float total=0;
    for(int base=0;base<n;base+=256){
        auto b=row+(base>>8)*bytes<T>(256);
        if constexpr(T==IQXS){
            int group=lane/4;
            int k=base/4+group*8+lane%4;
            int sub=(b[4+group/2]>>((group&1)*4))&15;
            int big=(*reinterpret_cast<const uint16_t*>(b+2)>>(group*2))&3;
            unsigned q=read4(b+8+lane*4);
            int v=dp(nonlinear(q),x->data[k],dp(nonlinear(q>>4),x->data[k+4],0));
            total+=float(v*(sub+big*16-32))*(halfval(b)*x->scale[k/8]);
        }else if constexpr(T==Q6K){
            int h=lane/16, k=(lane%16)*4;
            const auto part=[&](const Byte* src)->unsigned {
                auto p=reinterpret_cast<const uint16_t*>(src);
                return unsigned(p[0])+(unsigned(p[1])<<16);
            };
            unsigned q=part(b+h*64+k),hi=part(b+128+h*32+k%32)>>(k/16&2);
            #pragma unroll
            for(int j=0;j<2;j++){
                int pos=base+h*128+64*j+k;
                unsigned v=((q>>(4*j))&mask)|(((hi>>(4*j))&0x03030303u)<<4);
                int y=x->data[pos/4];
                int prod=dp(v,y,-32*dp(ones,y,0));
                total+=float(prod*int8_t(b[192+(pos%256)/16]))*(halfval(b+208)*x->scale[pos/32]);
            }
        }else{
            unsigned packed=read4(b+(T==Q5K?48:16)+4*lane);
            unsigned hi=T==Q5K?read4(b+16+(lane&7)*4):0;
            auto s=b+4;
            #pragma unroll
            for(int j=0;j<2;j++){
                int slot=2*(lane/8)+j;
                int a=slot<4?s[slot]&63:(s[slot+4]&15)+((s[slot-4]>>6)<<4);
                int z=slot<4?s[slot+4]&63:(s[slot+4]>>4)+((s[slot]>>6)<<4);
                unsigned v=((packed>>(j*4))&mask)|(((hi>>slot)&ones)<<4);
                int k=base/4+slot*8+lane%8;
                int y=x->data[k];
                float p=halfval(b)*float(a*dp(v,y,0))-halfval(b+2)*float(z*dp(ones,y,0));
                total+=p*x->scale[k/8];
            }
        }
    }
    return sum32(total);
}
__global__ void quantRoutes(Quant *tmp,const float* x) {
    tmp+=blockIdx.z*8; x+=blockIdx.z*STRIDE;
    int t=threadIdx.x;
    x+=blockIdx.x*512;
    tmp+=blockIdx.x;
    float4 v=reinterpret_cast<const float4*>(x)[t];
    float top=fmaxf(fmaxf(fabsf(v.x),fabsf(v.y)),fmaxf(fabsf(v.z),fabsf(v.w)));
    for(int s=4;s;s>>=1)top=fmaxf(top,__shfl_xor(top,s,32));
    float mul=top==0.f?0.f:127.f/top;
    tmp->data[t]=int(unsigned(qbyte(v.x,mul))|(unsigned(qbyte(v.y,mul))<<8)|
               (unsigned(qbyte(v.z,mul))<<16)|(unsigned(qbyte(v.w,mul))<<24));
    if(!(t&7))tmp->scale[t/8]=top/127.f;
}
// Q8 experts keep every scale and byte. Each 32-lane wave computes a row.
// The layout is the same as repack8 with all experts concatenated by row.
template<int IN> DEV float expert8(const Byte *weights,int row,const Quant* u) {
    constexpr size_t elements=256ull*512*H;
    auto d=reinterpret_cast<const __half*>(weights)+size_t(row)*(IN/32);
    auto packed=reinterpret_cast<const int4*>(weights+elements/16+size_t(row)*IN);
    float total=0;
    #pragma unroll
    for(int j=threadIdx.x&31;j<IN/16;j+=32){
        int4 a=packed[j],b=reinterpret_cast<const int4*>(u->data)[j];
        int v=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))));
        total+=v*(__half2float(d[j/2])*u->scale[j/2]);
    }
    return sum32(total);
}
// One slot per (position, top-8 rank). Pair equal experts across positions
// before both projections. A negative slot is already handled by its peer.
// The shared expert has different math and stays on its original path.
__global__ void pairRoutes(const Routes *rt,int *pairs,int count){
    int i=threadIdx.x;
    __shared__ unsigned slots[256];
    slots[i]=0;
    __syncthreads();
    int p=i/8,k=i%8;
    int expert=p<count?rt[p].index[k]:0;
    if(p<count)atomicOr(&slots[expert],unsigned(k+1)<<(4*p));
    __syncthreads();
    if(p>=count)return;
    unsigned mask=slots[expert];
    // An expert occurs at most once in each top-8. Count preceding hits.
    unsigned hits=(mask|(mask>>1)|(mask>>2)|(mask>>3))&0x11111u;
    int rank=__popc(hits&((1u<<(4*p))-1));
    unsigned next=hits&~((1u<<(4*p+4))-1);
    int peer=i;
    if(next){
        int pos=(__ffs(next)-1)/4;
        peer=pos*8+int((mask>>(4*pos))&15)-1;
    }
    pairs[i]=(rank&1)?-1:peer;
}
// Each wave reads a single packed row and applies it to two inputs.
// Keep the original integer dot, scales and reduction order for each column.
template<int IN> DEV float2 expertPair8(const Byte *weights,int row,const Quant* u,const Quant* v) {
    constexpr size_t elements=256ull*512*H;
    auto d=reinterpret_cast<const __half*>(weights)+size_t(row)*(IN/32);
    auto packed=reinterpret_cast<const int4*>(weights+elements/16+size_t(row)*IN);
    float x=0,y=0;
    #pragma unroll
    for(int j=threadIdx.x&31;j<IN/16;j+=32){
        int4 a=packed[j],b=reinterpret_cast<const int4*>(u->data)[j],c=reinterpret_cast<const int4*>(v->data)[j];
        float scale=__half2float(d[j/2]);
        x+=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))))*(scale*u->scale[j/2]);
        y+=dp(a.w,c.w,dp(a.z,c.z,dp(a.y,c.y,dp(a.x,c.x,0))))*(scale*v->scale[j/2]);
    }
    return make_float2(sum32(x),sum32(y));
}
// All five verification columns need the shared expert. Unpack each
// weight once, preserving the 32-lane FP32 FMA sequence of dot<Q8>.
template<int IN> DEV void sharedFive(const Byte *w,const float *x,float (&t)[5]){
    #pragma unroll 4
    for(int j=threadIdx.x&31;j<IN;j+=32){
        float weight=unpack<Q8>(w,j);
        #pragma unroll
        for(int p=0;p<5;p++)t[p]=fmaf(weight,x[p*STRIDE+j],t[p]);
    }
    #pragma unroll
    for(int p=0;p<5;p++)t[p]=sum32(t[p]);
}
// Eight routed experts run in one launch. The ninth is the shared Q8 projection.
template<int T,bool DOWN,int SHARED=Q8,bool PAIRED=false> __global__ void experts(const Byte* w,const Byte* up,const Byte* sw,
           const Byte* su,const float* x,float* y,const Routes* routes,const Quant* quant,const int *pairs=nullptr) {
    const auto *inputs=quant;
    auto *outputs=y;
    x+=blockIdx.z*STRIDE; y+=blockIdx.z*STRIDE; routes+=blockIdx.z;
    if(quant)quant+=blockIdx.z*8;
    constexpr int n=DOWN?512:H, rows=DOWN?H:512;
    int k=blockIdx.y,r=blockIdx.x*4+threadIdx.x/32;
    auto input=x+(DOWN?k*n:0);
    float v=0;
    if(k==8){
        if constexpr(PAIRED&&SHARED==Q8){
            if(gridDim.z==5){
                if(blockIdx.z)return;
                float a[5]{},b[5]{};
                sharedFive<n>(sw+r*bytes<Q8>(n),input,a);
                if constexpr(!DOWN)sharedFive<n>(su+r*bytes<Q8>(n),input,b);
                #pragma unroll
                for(int p=0;p<5;p++)if(!(threadIdx.x&31))
                    y[p*STRIDE+k*rows+r]=DOWN?a[p]:swish(a[p])*b[p];
                return;
            }
        }
        v=dot<SHARED>(sw+r*bytes<SHARED>(n),input,n);
        if constexpr(!DOWN)v=swish(v)*dot<SHARED>(su+r*bytes<SHARED>(n),input,n);
    }else if constexpr(T==Q8){
        int row=routes->index[k]*rows+r;
        if constexpr(PAIRED){
            int i=blockIdx.z*8+k,peer=pairs[i];
            if(peer<0)return;
            if(peer!=i){
                auto a=quant+(DOWN?k:0),b=inputs+(DOWN?peer:peer/8*8);
                float2 t=expertPair8<n>(w,row,a,b);
                if constexpr(!DOWN){
                    auto u=expertPair8<n>(up,row,a,b);
                    t.x=swish(t.x)*u.x;
                    t.y=swish(t.y)*u.y;
                }
                if(!(threadIdx.x&31)){
                    y[k*rows+r]=t.x;
                    outputs[peer/8*STRIDE+(peer%8)*rows+r]=t.y;
                }
                return;
            }
        }
        size_t off=size_t(row)*bytes<Q8>(n);
        v=quant?expert8<n>(w,row,quant+(DOWN?k:0)):dot<Q8>(w+off,input,n);
        if constexpr(!DOWN)v=swish(v)*(quant?expert8<n>(up,row,quant):dot<Q8>(up+off,input,n));
    }else{
        int off=(routes->index[k]*rows+r)*bytes<T>(n);
        v=quant?kprod<T>(w+off,quant+(DOWN?k:0),n):dot<T>(w+off,input,n);
        if constexpr(!DOWN)v=swish(v)*(quant?kprod<T>(up+off,quant,n):dot<T>(up+off,input,n));
    }
    if(!(threadIdx.x&31))y[k*rows+r]=v;
}
}

namespace rdna {

// Low-output projections otherwise leave most SIMD units idle.
__global__ void splitHC(const Byte* weights,const Quant *q,float *y,int rows) {
    q+=blockIdx.z*8; y+=blockIdx.z*STRIDE;
    auto d=reinterpret_cast<const __half*>(weights)+blockIdx.x*256;
    auto packed=reinterpret_cast<const int4*>(weights+size_t(rows)*512)+blockIdx.x*512;
    float total=0;
    for(int j=threadIdx.x;j<512;j+=256) {
        int4 a=packed[j],b=reinterpret_cast<const int4*>(q->data)[j];
        int v=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))));
        total+=v*(__half2float(d[j/2])*q->scale[j/2]);
    }
    total=reduce<256>(total)*.25f;
    if(!threadIdx.x)y[blockIdx.x]=blockIdx.x<256?swish(total):total;
}
template<int W> __global__ void routerBatch(const float *w,const float *s,const float *x,float *g){
    const auto a=reinterpret_cast<const float4*>(blockIdx.x<256?w+blockIdx.x*H:s);
    float t[W]{};
    #pragma unroll
    for(int i=threadIdx.x;i<H/4;i+=128){
        auto v=a[i];
        #pragma unroll
        for(int p=0;p<W;p++){
            auto u=reinterpret_cast<const float4*>(x+p*STRIDE)[i];
            t[p]+=v.x*u.x+v.y*u.y+v.z*u.z+v.w*u.w;
        }
    }
    #pragma unroll
    for(int p=0;p<W;p++){
        float result=reduce<128>(t[p]);
        if(!threadIdx.x)g[p*STRIDE+blockIdx.x]=result;
    }
}
__global__ void routerDot(const float *w,const float *s,const float *x,float *g){
    x+=blockIdx.z*STRIDE; g+=blockIdx.z*STRIDE;
    const auto a=reinterpret_cast<const float4*>(blockIdx.x<256?w+blockIdx.x*H:s);
    const auto b=reinterpret_cast<const float4*>(x);
    float t=0;
    #pragma unroll
    for(int i=threadIdx.x;i<H/4;i+=128){
        auto v=a[i],u=b[i];
        t+=v.x*u.x+v.y*u.y+v.z*u.z+v.w*u.w;
    }
    t=reduce<128>(t);
    if(!threadIdx.x)g[blockIdx.x]=t;
}
}

// Apply one Q8 weight tile to neighboring positions. Accumulation order
// within each wave matches mat8 so that direct and tiled paths can be compared.
namespace rdna {
template<int IN,int W=4> __global__ void fourQ8(const Byte *weights,const Quant *q,float *y,int rows){
    int r=blockIdx.x*4+threadIdx.x/32,l=threadIdx.x&31;
    if(r>=rows)return;
    auto d=reinterpret_cast<const __half*>(weights)+size_t(r)*(IN/32);
    auto packed=weights+size_t(rows)*(IN/16)+size_t(r)*IN;
    int first=W*blockIdx.z;
    float total[W]{};
    for(int j=l;j<IN/16;j+=32){
        int4 a=reinterpret_cast<const int4*>(packed)[j];
        float w=__half2float(d[j/2]);
        #pragma unroll
        for(int p=0;p<W;p++){
            auto u=q+8*(first+p);
            int4 b=reinterpret_cast<const int4*>(u->data)[j];
            int v=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))));
            total[p]+=v*(w*u->scale[j/2]);
        }
    }
    #pragma unroll
    for(int p=0;p<W;p++){
        float value=sum32(total[p]);
        if(!l)y[(rows==V?V:STRIDE)*(first+p)+r]=value;
    }
}
}
namespace rdna {
// Draft-only inputs. A proposal combines the previous trunk activation (or
// the previous draft activation) with the embedding of the last known ID.
constexpr int SHORTLIST=32768;
// The full output matrix stays intact. Only the draft ranks this subset.
// Copy one Q8 row, with its own 64 half scales, into a compact head.
__global__ void headRows(const Byte *full,Byte *head,const int *ids,int rows){
    int i=blockIdx.x,j=threadIdx.x,src=ids[i];
    if(j<H/32)
        reinterpret_cast<uint16_t*>(head)[i*(H/32)+j]=
            reinterpret_cast<const uint16_t*>(full)[src*(H/32)+j];
    auto dst=reinterpret_cast<int4*>(head+rows*(H/16));
    auto data=reinterpret_cast<const int4*>(full+V*(H/16));
    dst[i*(H/16)+j]=data[src*(H/16)+j];
}
// Feed the next proposal on device. No target state or target logits are
// modified here. Invalid proposals are sanitized, then rejected on the host.
__global__ void chain(Step* step,const Pick *picks,Pick *out,const int *ids,int rows){
    Pick p=picks[0];
    if(p.id<0||p.id>=rows)p.id=-1;
    else if(ids)p.id=ids[p.id];
    *out=p;
    step->id=p.id<0?0:p.id;
    step->pos++;
}
__global__ void saveTrunk(const float* h,float* history,const Step* steps){
    int i=blockIdx.x*256+threadIdx.x;
    history[steps[blockIdx.z].pos*N+i]=h[blockIdx.z*STRIDE+i];
}
template<int T> __global__ void draftInput(float* dst,const float* history,const float* dh,
                           const Byte* words,const Step* steps,const float* en,
                           const float* hn,bool chained){
    int b=blockIdx.z,i=threadIdx.x;
    const auto &s=steps[b];
    auto e=words+size_t(s.id)*bytes<T>(H);
    auto h=chained?dh:history+s.pos*N;
    dst+=b*STRIDE;
    // One normalization of the whole N-dimensional residual, one of the embedding.
    if(!blockIdx.x){
        float ss=0;
        for(int j=i;j<N;j+=256)ss+=h[j]*h[j];
        float inv=rsqrtf(reduce<256>(ss)/N+1e-6f);
        for(int j=i;j<N;j+=256)dst[(j/H)*2*H+H+j%H]=h[j]*inv*hn[j];
    }else{
        float ss=0;
        float z[8];
        for(int k=0;k<8;k++){
            z[k]=unpack<T>(e,i+256*k);
            ss+=z[k]*z[k];
        }
        float inv=rsqrtf(reduce<256>(ss)/H+1e-6f);
        for(int j=i;j<H;j+=256){
            float v=z[j/256]*inv*en[j];
            for(int k=0;k<4;k++)dst[k*2*H+j]=v;
        }
    }
}
template<int T> __global__ void draftEH(const Byte* w,const float* in,float* dst){
    int r=blockIdx.x*4+threadIdx.x/32, stream=blockIdx.y;
    float y=dot<T>(w+size_t(r)*bytes<T>(2*H),in+blockIdx.z*STRIDE+stream*2*H,2*H);
    if(!(threadIdx.x&31))dst[blockIdx.z*STRIDE+stream*H+r]=y;
}
__global__ void draftMove(const Byte* w,const Quant *input,float *y,int width){
    int r=blockIdx.x*4+threadIdx.x/32;
    float v=kprod<Q5K>(w+size_t(r)*bytes<Q5K>(width),input+blockIdx.z*8,width);
    if(!(threadIdx.x&31))y[STRIDE*blockIdx.z+r]=v;
}
} // namespace rdna
namespace rdna {
// Share both projections of the residual mixer across four positions.
// Reductions use the same lane order as splitHC and mat8<256,false>.
template<int W=4> __global__ void fourDown(const Byte* weights,const Quant *q,float *y,int rows) {
    auto d=reinterpret_cast<const __half*>(weights)+blockIdx.x*256;
    auto packed=reinterpret_cast<const int4*>(weights+size_t(rows)*512)+blockIdx.x*512;
    float total[W]{};
    int base=W*blockIdx.z;
    for(int j=threadIdx.x;j<512;j+=256) {
        int4 a=packed[j];
        float w=__half2float(d[j/2]);
        #pragma unroll
        for(int p=0;p<W;p++){
            auto u=q+8*(base+p);
            int4 b=reinterpret_cast<const int4*>(u->data)[j];
            int v=dp(a.w,b.w,dp(a.z,b.z,dp(a.y,b.y,dp(a.x,b.x,0))));
            total[p]+=v*(w*u->scale[j/2]);
        }
    }
    #pragma unroll
    for(int p=0;p<W;p++){
        float v=reduce<256>(total[p])*.25f;
        if(!threadIdx.x)y[(base+p)*STRIDE+blockIdx.x]=blockIdx.x<256?swish(v):v;
    }
}
template<int W=4> __global__ void fourUp(const Byte* weights,const float* x,float* y,int rows){
    int r=blockIdx.x*4+threadIdx.x/32,l=threadIdx.x&31;
    auto d=reinterpret_cast<const __half*>(weights)+r*8;
    auto packed=reinterpret_cast<const int*>(weights+rows*16)+r*64;
    int base=W*blockIdx.z;
    float total[W]{};
    #pragma unroll
    for(int j=l;j<64;j+=32){
        int a=packed[j];
        float w=__half2float(d[j/8]);
        #pragma unroll
        for(int p=0;p<W;p++){
            float4 b=reinterpret_cast<const float4*>(x+(base+p)*STRIDE)[j];
            float v=float(int8_t(a))*b.x+float(int8_t(a>>8))*b.y+
                    float(int8_t(a>>16))*b.z+float(a>>24)*b.w;
            total[p]+=v*w;
        }
    }
    #pragma unroll
    for(int p=0;p<W;p++){
        float v=sum32(total[p]);
        if(!l)y[(base+p)*STRIDE+r]=v;
    }
}
}
