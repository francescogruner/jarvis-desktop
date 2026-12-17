// Private Q4 copy of the MTP projections. No aliasing with target weights.
// One half scale and 16 bytes per group of 32. Low nibbles hold lanes
// 0..15, high nibbles hold 16..31, both signed two's complement.
#pragma once
#include "amd_ops.hpp"
namespace rdna {
DEV void packProposalGroup(const int8_t *src,float d,Byte *out,int group,int groups){
    int peak=0;
    #pragma unroll
    for(int j=0;j<32;j++){
        int v=src[j];
        if(abs(v)>abs(peak))peak=v;
    }
    float step=-float(peak)*.125f;
    float inv=peak?1.f/step:0.f;
    reinterpret_cast<__half*>(out)[group]=__float2half(d*step);
    auto packed=out+2*groups+16*group;
    #pragma unroll
    for(int j=0;j<16;j++){
        int x=max(-8,min(7,__float2int_rn(src[j]*inv)));
        int y=max(-8,min(7,__float2int_rn(src[j+16]*inv)));
        packed[j]=Byte((x&15)|((y&15)<<4));
    }
}
// The head selects rows from the packed Q8 target. A null remap selects a prefix.
__global__ void headProposal4(const Byte *full,Byte *head,const int *ids,int rows){
    int row=blockIdx.x,j=threadIdx.x;
    int g=(ids?ids[row]:row)*(H/32)+j;
    auto values=reinterpret_cast<const int8_t*>(full+V*(H/16))+32*g;
    packProposalGroup(values,__half2float(reinterpret_cast<const __half*>(full)[g]),
                      head,row*(H/32)+j,rows*(H/32));
}
// Exclusive tensors of block 40 are converted in chunks from GGUF Q8_0.
__global__ void repackProposal4(const Byte *src,Byte *out,int base,int count,int groups){
    int i=blockDim.x*blockIdx.x+threadIdx.x;
    if(i<count)packProposalGroup(reinterpret_cast<const int8_t*>(src+34*i+2),
                                halfval(src+34*i),out,base+i,groups);
}
DEV int sign4(unsigned x){
    return int((x&0x07070707u)|((x&0x08080808u)*31u));
}
DEV int dotHalf4(uint4 a,int4 b,int sum){
    return dp(sign4(a.w),b.w,dp(sign4(a.z),b.z,dp(sign4(a.y),b.y,dp(sign4(a.x),b.x,sum))));
}
DEV float dotProposal4(const Byte *w,int row,int rows,int n,const Quant *input){
    int start=row*(n/32);
    auto scale=reinterpret_cast<const __half*>(w)+start;
    auto data=reinterpret_cast<const uint4*>(w+rows*(n/16))+start;
    auto q=reinterpret_cast<const int4*>(input->data);
    float sum=0;
    for(int j=threadIdx.x&31;j<n/32;j+=32){
        uint4 u=data[j];
        uint4 v=make_uint4(u.x>>4,u.y>>4,u.z>>4,u.w>>4);
        int a=dotHalf4(u,q[2*j],0);
        int val=dotHalf4(v,q[2*j+1],a);
        sum+=val*(__half2float(scale[j])*input->scale[j]);
    }
    return sum32(sum);
}
__global__ void moveProposal4(const Byte *w,const Quant *q,float *y,int n,int rows,bool down=false){
    int row=blockIdx.x*4+threadIdx.x/32;
    if(row>=rows)return;
    float z=dotProposal4(w,row,rows,n,q+8*blockIdx.z);
    if(down)z=row<256?swish(z*.25f):z*.25f;
    if(!(threadIdx.x&31))y[STRIDE*blockIdx.z+row]=z;
}
__global__ void ehProposal4(const Byte *w,const Quant *q,float *h){
    int row=blockIdx.x*4+threadIdx.x/32;
    float z=dotProposal4(w,row,H,2*H,q+8*blockIdx.z+blockIdx.y);
    if(!(threadIdx.x&31))h[STRIDE*blockIdx.z+blockIdx.y*H+row]=z;
}
// The draft router is evaluated for one position. Inputs include the
// ninth (shared) expert on the down projection.
template<bool DOWN> __global__ void expertsProposal4(const Byte *w,const Byte *u,const Byte *sw,
                                const Byte *su,const Quant *q,const Routes *rt,float *out){
    constexpr int n=DOWN?512:H,m=DOWN?H:512;
    int k=blockIdx.y,r=blockIdx.x*4+threadIdx.x/32;
    int row=k==8?r:rt->index[k]*m+r,rows=k==8?m:256*m;
    float z=dotProposal4(k==8?sw:w,row,rows,n,q+(DOWN?k:0));
    if constexpr(!DOWN)z=swish(z)*dotProposal4(k==8?su:u,row,rows,n,q);
    if(!(threadIdx.x&31))out[k*m+r]=z;
}
}
