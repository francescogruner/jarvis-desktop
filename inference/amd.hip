// Qwen4 35B-A3B short-context text inference, one private session per process.
#include "gguf.hpp"
#include "tokenizer.hpp"
#include "amd_ops.hpp"
#include "amd_draft4.hpp"
#include <chrono>
#include <sstream>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <unordered_map>
#include <vector>
#include <sys/mman.h>
#include <thread>
#include <fstream>
#include <type_traits>
#include <algorithm>
namespace rdna {
using std::string;
using std::vector;
using std::runtime_error;
using Dim = vector<uint64_t>;
static double now(){return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();}
struct Memory {
    vector<void*> blocks;
    template<class T> T *get(size_t n=1){
        void *ptr=nullptr;
        HIP(hipMalloc(&ptr,n*sizeof(T)));
        blocks.push_back(ptr);
        return static_cast<T*>(ptr);
    }
    ~Memory(){for(auto ptr:blocks)(void)hipFree(ptr);}
};
struct Decoder {
    const GGUF &file;
    Memory mem;
    std::unordered_map<string,Byte*> gpu;
    const Tensor &table;
    vector<int64_t> factors,offsets,sizes;
    hipStream_t stream=nullptr;
    hipGraphExec_t graphs[12]{};
    int batch=1;
    bool tiled=true;
    bool eager,fast,spec,trace=false,bf16=false,q8=false;
    bool head4=false,block4=false,fuse=false;
    int width;
    float *rollback=nullptr,*hidden=nullptr,*draft_kv=nullptr;
    Byte* staging;
    Quant* quant;
    Step *step;
    Pick *picks,*proposals=nullptr;
    int *remap=nullptr,shortlist=SHORTLIST;
    Byte *head=nullptr;
    Routes *rt;
    int *pairs;
    static constexpr int BASE=REC+10*MAXCTX*1024;
    int STATE=BASE;
    float *state,*backup,*h,*xn,*lo,*gate,*x,*y,*qkv,*att,*buf,*g,*prob,*proj,*logits;
    string prefix;
    vector<int> cached;
    size_t model_bytes=0;

    Decoder(const GGUF& f,bool eager_mode,bool fast_mode,int nproposals,const vector<int>& vocab,const string& draft4,bool fusion):file(f),table(f.at("per_layer_token_embd.weight")),
        factors(f.ints("qwen4exp.ple.layer_multipliers")),offsets(f.ints("qwen4exp.ple.head_offsets")),
        sizes(f.ints("qwen4exp.ple.head_vocab_sizes")),eager(eager_mode),fast(fast_mode),spec(nproposals!=0),width(nproposals+1){
        hipDeviceProp_t prop{};
        HIP(hipGetDeviceProperties(&prop,0));
        if(prop.warpSize!=32 || string(prop.gcnArchName).find("gfx1151")!=0)
            throw runtime_error("this build requires gfx1151 wave32");
        if(f.ints("qwen4exp.attention.indexer.top_k").at(0)<MAXCTX)throw runtime_error("unsupported attention window");
        bf16=f.at("output.weight").type==BF16;
        q8=table.type==Q8;
        fuse=fusion&&fast&&q8;
        head4=draft4=="head"||draft4=="all";
        block4=draft4=="block"||draft4=="all";
        if((head4||block4)&&(!q8||!fast||!spec))throw runtime_error("Q4 proposals need a Q8 target, --int8 and --draft");
        if(bf16&&(fast||spec))throw runtime_error("BF16 requires unmodified activations and no draft");
        if(f.str("general.architecture")!="qwen4exp" || table.type!=(bf16?BF16:q8?Q8:IQNL) ||
           table.shape.size()!=2 || table.shape[0]!=128 || factors.size()!=3 ||
           offsets.size()!=16 || sizes.size()!=16)throw runtime_error("unsupported Qwen4 PLE");
        for(int i=0;i<16;i++)
            if(offsets[i]<0||sizes[i]<1||uint64_t(offsets[i])+uint64_t(sizes[i])>table.shape[1])
                throw runtime_error("bad PLE metadata");
        size_t free_bytes,total;
        HIP(hipMemGetInfo(&free_bytes,&total));
        const uint64_t need=uint64_t(bf16?69:q8?39:26)<<30;
        if(free_bytes<need)throw runtime_error(bf16?"BF16 needs 69 GiB free on the GPU":"insufficient free device memory");
        auto begin=uintptr_t(table.data)&~uintptr_t(4095);
        madvise((void*)begin,table.bytes+uintptr_t(table.data)-begin,MADV_RANDOM);
        HIP(hipStreamCreateWithFlags(&stream,hipStreamNonBlocking));
        step=mem.get<Step>(BLOCK);
        staging=mem.get<Byte>(32u<<20);quant=mem.get<Quant>(8*BLOCK);
        picks=mem.get<Pick>(5*256);
        if(spec){
            proposals=mem.get<Pick>(4);
            STATE+=MAXCTX*N;
            rollback=mem.get<float>(width*SAVE);
            draft_kv=mem.get<float>(MAXCTX*1024);
        }
        rt=mem.get<Routes>(BLOCK);
        pairs=mem.get<int>(8*BLOCK);
        state=mem.get<float>(STATE);backup=mem.get<float>(STATE);
        if(spec)hidden=state+BASE;
        h=mem.get<float>(STRIDE*BLOCK);xn=mem.get<float>(STRIDE*BLOCK);lo=mem.get<float>(STRIDE*BLOCK);
        gate=mem.get<float>(STRIDE*BLOCK);x=mem.get<float>(STRIDE*BLOCK);y=mem.get<float>(STRIDE*BLOCK);
        qkv=mem.get<float>(STRIDE*BLOCK);att=mem.get<float>(STRIDE*BLOCK);buf=mem.get<float>(STRIDE*BLOCK);
        g=mem.get<float>(STRIDE*BLOCK);prob=mem.get<float>(STRIDE*BLOCK);
        proj=mem.get<float>(STRIDE*BLOCK);logits=mem.get<float>(5*V);
        HIP(hipMemset(step,0,sizeof(Step)));HIP(hipMemset(state,0,STATE*4));
        HIP(hipMemset(lo,0,288*4));
        HIP(hipDeviceSynchronize());
        // First pass uploads weights and validates every shape before capturing any graph.
        forward(true);
        if(!vocab.empty()){
            shortlist=int(vocab.size());
            remap=mem.get<int>(shortlist);
            HIP(hipMemcpyAsync(remap,vocab.data(),shortlist*sizeof(int),hipMemcpyHostToDevice,stream));
        }
        if(remap||head4){
            const Byte* full=weight("output.weight",Q8,{H,V},true);
            head=mem.get<Byte>(size_t(shortlist)*(head4?H/32*18:bytes<Q8>(H)));
            if(head4)headProposal4<<<shortlist,H/32,0,stream>>>(full,head,remap,shortlist);
            else headRows<<<shortlist,H/16,0,stream>>>(full,head,remap,shortlist);
        }
        if(spec)propose(1,false,true);
        HIP(hipStreamSynchronize(stream));
        HIP(hipGetLastError());
        if(!eager)for(int tail=0;tail<(spec?12:4);tail++){
            hipGraph_t graph=nullptr;
            HIP(hipStreamBeginCapture(stream,hipStreamCaptureModeThreadLocal));
            dispatch(tail);
            HIP(hipStreamEndCapture(stream,&graph));
            HIP(hipGraphInstantiate(&graphs[tail],graph,nullptr,nullptr,0));
            HIP(hipGraphDestroy(graph));
        }
    }
    ~Decoder(){
        for(auto g:graphs)if(g)(void)hipGraphExecDestroy(g);
        if(stream)(void)hipStreamDestroy(stream);
    }
    const Byte *weight(const string &name,int type,Dim shape,bool reorder=false){
        const auto key=prefix+name;
        auto found=gpu.find(key);
        if(found!=gpu.end())return found->second;
        auto& t=file.at(key);
        if(t.type!=unsigned(type)||t.shape!=shape)throw runtime_error("wrong shape or format: "+key);
        // Only block 40 owns Q4 weights. Embeddings and the original
        // full-vocabulary target projection are never converted in place.
        bool compress=block4&&prefix=="blk.40."&&type==Q8;
        size_t allocation=compress?t.bytes/34*18:t.bytes;
        model_bytes+=allocation;
        if(model_bytes>(uint64_t(bf16?66:q8?36:24)<<30))throw runtime_error("weight budget");
        auto p=mem.get<Byte>(allocation);
        // Upload in small chunks so that the mmap can be reclaimed under pressure.
        if(reorder||compress){
            size_t groups=t.bytes/34;
            // Each upload covers a multiple of 32-value blocks.
            for(size_t base=0;base<groups;base+=1u<<19){
                int num=int(std::min<size_t>(1u<<19,groups-base));
                HIP(hipMemcpyAsync(staging,t.data+34*base,34*num,hipMemcpyHostToDevice,stream));
                if(compress)repackProposal4<<<(num+127)/128,128,0,stream>>>(staging,p,int(base),num,int(groups));
                else repack8<<<(num*16+255)/256,256,0,stream>>>(
                  reinterpret_cast<const uint16_t*>(staging),reinterpret_cast<uint16_t*>(p)+base,num,
                  groups-base+base*16);
                HIP(hipStreamSynchronize(stream));
            }
        }else{
            constexpr size_t step_bytes=8u<<20;
            for(size_t off=0;off<t.bytes;off+=step_bytes)
                HIP(hipMemcpy(p+off,t.data+off,std::min(step_bytes,t.bytes-off),hipMemcpyHostToDevice));
        }
        // The device copy is complete. Release this process's page-table
        // entries for whole source pages only. PLE stays mapped for lookups.
        if(t.bytes>=1u<<20){
            auto begin=(uintptr_t(t.data)+4095)&~uintptr_t(4095);
            auto end=(uintptr_t(t.data)+t.bytes)&~uintptr_t(4095);
            if(end>begin)(void)madvise(reinterpret_cast<void*>(begin),end-begin,MADV_DONTNEED);
        }
        gpu.emplace(key,p);
        return p;
    }
    const float *f32(const string& name,Dim shape){
        return reinterpret_cast<const float*>(weight(name,F32,shape));
    }
    // Specialize the verification graph once at capture. Prefill handles
    // either a single position or a multiple of four.
    template<class Fn> void tile(Fn fn){
        if(batch==2)fn(std::integral_constant<int,2>{});
        else if(batch==3)fn(std::integral_constant<int,3>{});
        else if(batch==5)fn(std::integral_constant<int,5>{});
        else fn(std::integral_constant<int,4>{});
    }
    template<int T=Q8> void mv(const string& name,const float *src,float *dst,unsigned n,unsigned rows,bool vector=false,bool ready=false){
        if(bf16&&T==Q8){
            auto b=weight(name,BF16,vector?Dim{n}:Dim{n,rows});
            gemv<BF16><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(b,src,dst,n,rows);
            return;
        }
        auto w=weight(name,T,vector?Dim{n}:Dim{n,rows},T==Q8);
        if constexpr(T==Q8){
            if(fast&&n>=512&&!ready)quant8<<<dim3(n/512,1,batch),128,0,stream>>>(quant,src);
            if(n==256&&batch>1)tile([&](auto group){
                constexpr int W=decltype(group)::value;
                fourUp<W><<<dim3(rows/4,1,batch/W),128,0,stream>>>(w,src,dst,rows);
            });
            else if(n==256)mat8<256,false><<<dim3(rows/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
            else if(n==2048)packed<2048>(w,src,dst,rows);
            else if(n==4096)packed<4096>(w,src,dst,rows);
            else if(n==8192){
                if(fast&&batch>1)tile([&](auto group){
                    constexpr int W=decltype(group)::value;
                    fourDown<W><<<dim3(rows,1,batch/W),256,0,stream>>>(w,quant,dst,rows);
                });
                else if(fast)splitHC<<<dim3(rows,1,batch),256,0,stream>>>(w,quant,dst,rows);
                else packed<8192>(w,src,dst,rows);
            }
            else throw runtime_error("unsupported Q8 dimension");
        }else gemv<T><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,dst,n,rows);
    }
    template<int D> void packed(const Byte* w,const float* src,float* dst,int rows){
        if(fast&&batch>1)tile([&](auto group){
            constexpr int W=decltype(group)::value;
            fourQ8<D,W><<<dim3((rows+3)/4,1,batch/W),128,0,stream>>>(w,quant,dst,rows);
        });
        else if(fast)mat8<D,true><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
        else mat8<D,false><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
    }
    void mix4(const string& key,bool last=false){
        auto norm=f32(key+"norm.weight",{N});
        if(fuse)norm4<true><<<dim3(4,1,batch),256,0,stream>>>(xn,h,norm,quant);
        else norm4<><<<dim3(4,1,batch),256,0,stream>>>(xn,h,norm);
        mv(key+(last?"down.weight":"down_inject.weight"),xn,lo,N,last?256:260,false,fuse);
        if(!fast)hcLow<<<dim3(1,1,batch),288,0,stream>>>(lo);
        mv(key+"up.weight",lo,gate,256,N);
        if(fuse)mix<true><<<dim3(8,1,batch),256,0,stream>>>(x,xn,gate,quant);
        else mix<><<<dim3(8,1,batch),256,0,stream>>>(x,xn,gate);
    }
    template<int T,bool DOWN,int SHARED> void expert(){
        constexpr unsigned n=DOWN?512:H,m=DOWN?H:512;
        string stem=DOWN?"ffn_down":"ffn_gate";
        const Byte *w=weight(stem+"_exps.weight",T,{n,m,256},T==Q8&&fast);
        const Byte *sw=weight(stem+"_shexp.weight",SHARED,{n,m});
        const Byte *u=DOWN?nullptr:weight("ffn_up_exps.weight",T,{n,m,256},T==Q8&&fast);
        const Byte *su=DOWN?nullptr:weight("ffn_up_shexp.weight",SHARED,{n,m});
        if(block4&&prefix=="blk.40."){
            if(T!=Q8||SHARED!=Q8||batch!=1)throw runtime_error("invalid Q4 proposal projection");
            if constexpr(DOWN)quantRoutes<<<9,128,0,stream>>>(quant,buf);
            else quant8<<<4,128,0,stream>>>(quant,x);
            expertsProposal4<DOWN><<<dim3(m/4,9),128,0,stream>>>(w,u,sw,su,quant,rt,DOWN?proj:buf);
            return;
        }
        if(fast){
            if constexpr(DOWN)quantRoutes<<<dim3(8,1,batch),128,0,stream>>>(quant,buf);
            else if(!fuse||prefix=="blk.40.")quant8<<<dim3(4,1,batch),128,0,stream>>>(quant,x);
        }
        if constexpr(T==Q8){
            if(q8&&fast&&batch>=2&&batch<=5&&file.at(prefix+"ffn_gate_exps.weight").type==Q8){
                if constexpr(!DOWN)pairRoutes<<<1,256,0,stream>>>(rt,pairs,batch);
                experts<T,DOWN,SHARED,true><<<dim3(m/4,9,batch),128,0,stream>>>(w,u,sw,su,DOWN?buf:x,DOWN?proj:buf,rt,quant,pairs);
                return;
            }
        }
        experts<T,DOWN,SHARED><<<dim3(m/4,9,batch),128,0,stream>>>(w,u,sw,su,DOWN?buf:x,DOWN?proj:buf,rt,fast?quant:nullptr);
    }
    template<int SHARED=Q8> void moe(){
        auto rw=f32("ffn_gate_inp.weight",{H,256});
        auto rs=f32("ffn_gate_inp_shexp.weight",bf16?Dim{H,1}:Dim{H});
        if(batch==5)routerBatch<5><<<257,128,0,stream>>>(rw,rs,x,g);
        else routerDot<<<dim3(257,1,batch),128,0,stream>>>(rw,rs,x,g);
        select8<<<dim3(1,1,batch),256,0,stream>>>(g,rt);
        if constexpr(SHARED==BF16){
            expert<BF16,false,BF16>();
            expert<BF16,true,BF16>();
            combineExperts<<<dim3(8,1,batch),256,0,stream>>>(h,proj,rt,g+256,lo+256);
            return;
        }
        switch(file.at(prefix+"ffn_gate_exps.weight").type){
            case IQXS:expert<IQXS,false,SHARED>();break;
            case Q8:expert<Q8,false,SHARED>();break;
            case Q4K:expert<Q4K,false,SHARED>();break;
            case Q5K:expert<Q5K,false,SHARED>();break;
            default:throw runtime_error("unsupported expert format");
        }
        switch(file.at(prefix+"ffn_down_exps.weight").type){
            case Q5K:expert<Q5K,true,SHARED>();break;
            case Q6K:expert<Q6K,true,SHARED>();break;
            case Q8:expert<Q8,true,SHARED>();break;
            default:throw runtime_error("unsupported expert down format");
        }
        combineExperts<<<dim3(8,1,batch),256,0,stream>>>(h,proj,rt,g+256,lo+256);
    }
    void forward(bool tail,int width=1){
        float *save=tail&&width>1?rollback:nullptr;
        batch=width;
        prefix="";
        if(bf16)embed<BF16,BF16><<<dim3(8,1,batch),256,0,stream>>>(weight("token_embd.weight",BF16,{H,V}),step,h,y);
        else if(q8)embed<Q8,Q8><<<dim3(8,1,batch),256,0,stream>>>(weight("token_embd.weight",Q8,{H,V}),step,h,y);
        else embed<Q5K,IQNL><<<dim3(8,1,batch),256,0,stream>>>(weight("token_embd.weight",Q5K,{H,V}),step,h,y);
        float *hist=state,*ssm=hist+9*N,*kv=ssm+30*(A*128+3*N);
        for(int layer=0;layer<40;layer++){
            prefix="blk."+std::to_string(layer)+".";
            if(layer==1){
                // The embedding from step must survive layer 0. Keep it in y.
                if(q8){
                    mv("ple_key.weight",y,gate,H,N);
                    mv("ple_value.weight",y,x,H,H);
                }else{
                    mv<BF16>("ple_key.weight",y,gate,H,N);
                    mv<BF16>("ple_value.weight",y,x,H,H);
                }
                norm4<><<<dim3(4,1,batch),256,0,stream>>>(gate,gate,f32("ple_norm_key.weight",{N}));
                norm4<><<<dim3(4,1,batch),256,0,stream>>>(xn,h,f32("ple_norm_query.weight",{N}));
                pleValue<<<dim3(4,1,batch),256,0,stream>>>(buf,gate,xn,x);
                norm4<><<<dim3(4,1,batch),256,0,stream>>>(xn,buf,f32("ple_norm_conv.weight",{N}));
                auto conv=reinterpret_cast<const uint16_t*>(weight("ple_conv1d.weight",bf16?BF16:F16,{4,N}));
                if(bf16)pleConv<BF16><<<32,256,0,stream>>>(h,buf,xn,hist,conv,step,batch,save);
                else pleConv<F16><<<32,256,0,stream>>>(h,buf,xn,hist,conv,step,batch,save);
            }
            mix4("hc_attn_");
            if(layer%4!=3){
                mv("attn_qkv_gate.weight",x,qkv,H,3*A,false,fuse);
                mv("ssm_beta_alpha.weight",x,g,H,64,false,fuse);
                auto record=save?save+9*N+(layer-layer/4)*LAYER_SAVE:nullptr;
                temporal<<<64,128,0,stream>>>(qkv,ssm,f32("ssm_conv1d.weight",{4,N}),g,
                    f32("ssm_a",{32}),f32("ssm_dt.bias",{32}),g+64,batch,record);
                delta<<<A/4,128,0,stream>>>(ssm+3*N,qkv,g+64,att,batch,record?record+3*N:nullptr);
                auto gateNorm=f32("ssm_norm.weight",{128});
                if(fuse)headGate<true><<<dim3(32,1,batch),128,0,stream>>>(att,qkv+N,gateNorm,quant);
                else headGate<><<<dim3(32,1,batch),128,0,stream>>>(att,qkv+N,gateNorm);
                ssm+=3*N+A*128;
                mv("ssm_out.weight",att,buf,A,H,false,fuse);
            }else{
                mv("attn_q.weight",x,qkv,H,N,false,fuse);
                mv("attn_k.weight",x,qkv+N,H,512,false,fuse);
                mv("attn_v.weight",x,qkv+N+512,H,512,false,fuse);
                rope<<<dim3(18,1,batch),256,0,stream>>>(qkv,qkv+N,qkv+N+512,kv,
                     f32("attn_q_norm.weight",{256}),f32("attn_k_norm.weight",{256}),step);
                scores<<<dim3(MAXCTX/4,16,batch),128,0,stream>>>(qkv,kv,prob,step);
                attend<<<dim3(16,1,batch),256,0,stream>>>(att,qkv,kv,prob,step);
                kv+=MAXCTX*1024;
                mv("attn_output.weight",att,buf,A,H);
            }
            inject4<<<dim3(8,1,batch),256,0,stream>>>(h,buf,lo+256);
            mix4("hc_ffn_");
            if(bf16)moe<BF16>();else moe();
        }
        if(spec)saveTrunk<<<dim3(N/256,1,batch),256,0,stream>>>(h,hidden,step);
        if(tail){
            prefix="";
            mix4("output_hc_",true);
            mv("output.weight",x,logits,H,V,false,fuse);
            maxima<<<dim3((V+1023)/1024,1,batch),256,0,stream>>>(logits,picks);
            winner<<<dim3(1,1,batch),256,0,stream>>>(picks,V);
        }
    }
    // Block 40 is only a proposer. Its weights and attention memory never
    // replace those of the target. The embedding stays in the GGUF layout.
    void propose(int count,bool chained,bool predict){
        if(q8)proposal<Q8>(count,chained,predict);
        else proposal<Q5K>(count,chained,predict);
    }
    template<int T> void proposal(int count,bool chained,bool predict){
        batch=count;
        prefix="";
        const Byte *words=weight("token_embd.weight",T,{H,V});
        prefix="blk.40.";
        draftInput<T><<<dim3(2,1,count),256,0,stream>>>(buf,hidden,h,words,step,
                f32("nextn.enorm.weight",{H}),f32("nextn.hnorm.weight",{N}),chained);
        const auto *eh=weight("nextn.eh_proj.weight",T,{2*H,H});
        if(block4){
            for(int j=0;j<4;j++)quant8<<<dim3(2*H/512,1,count),128,0,stream>>>(quant+j,buf+2*H*j);
            ehProposal4<<<dim3(H/4,4,count),128,0,stream>>>(eh,quant,h);
        }else draftEH<T><<<dim3(H/4,4,count),128,0,stream>>>(eh,buf,h);
        auto linear=[&](string name,const float *src,float *dst,int n,int rows){
            if(block4){
                auto w=weight(name,Q8,{unsigned(n),unsigned(rows)});
                quant8<<<dim3(n==256?1:n/512,1,count),n==256?64:128,0,stream>>>(quant,src);
                moveProposal4<<<dim3(rows/4,1,count),128,0,stream>>>(w,quant,dst,n,rows,n==N);
                return;
            }
            if constexpr(T==Q8){mv(name,src,dst,n,rows);return;}
            const auto *w=weight(name,Q5K,{unsigned(n),unsigned(rows)});
            if(n>=512){
                quant8<<<dim3(n/512,1,count),128,0,stream>>>(quant,src);
                draftMove<<<dim3(rows/4,1,count),128,0,stream>>>(w,quant,dst,n);
            }else gemv<Q5K><<<dim3(rows/4,1,count),128,0,stream>>>(w,src,dst,n,rows);
        };
        auto mix_draft=[&](string key,bool last=false){
            norm4<><<<dim3(4,1,count),256,0,stream>>>(xn,h,f32(key+"norm.weight",{N}));
            linear(key+(last?"down.weight":"down_inject.weight"),xn,lo,N,last?256:260);
            if(T!=Q8||!fast)hcLow<<<dim3(1,1,count),288,0,stream>>>(lo);
            linear(key+"up.weight",lo,gate,256,N);
            mix<><<<dim3(8,1,count),256,0,stream>>>(x,xn,gate);
        };
        mix_draft("hc_attn_");
        linear("attn_q.weight",x,qkv,H,N);
        linear("attn_k.weight",x,qkv+N,H,512);
        linear("attn_v.weight",x,qkv+N+512,H,512);
        rope<<<dim3(18,1,count),256,0,stream>>>(qkv,qkv+N,qkv+N+512,draft_kv,
              f32("attn_q_norm.weight",{256}),f32("attn_k_norm.weight",{256}),step);
        if(!predict)return;
        scores<<<dim3(MAXCTX/4,16),128,0,stream>>>(qkv,draft_kv,prob,step);
        attend<<<16,256,0,stream>>>(att,qkv,draft_kv,prob,step);
        linear("attn_output.weight",att,buf,A,H);
        inject4<<<8,256,0,stream>>>(h,buf,lo+256);
        mix_draft("hc_ffn_");
        moe<T>();
        mix_draft("nextn.hc_head_",true);
        prefix="";
        const auto *w=head?head:weight("output.weight",Q8,{H,V},true);
        quant8<<<4,128,0,stream>>>(quant,x);
        if(head4)moveProposal4<<<shortlist/4,128,0,stream>>>(w,quant,logits,H,shortlist);
        else mat8<H,true><<<shortlist/4,128,0,stream>>>(w,x,quant,logits,head?shortlist:V);
        maxima<<<shortlist/1024,256,0,stream>>>(logits,picks);
        winner<<<1,256,0,stream>>>(picks,shortlist);
    }
    void dispatch(int index){
        switch(index){
            case 0:forward(false);break;
            case 1:forward(true);break;
            case 2:forward(false,4);break;
            case 3:forward(false,BLOCK);break;
            case 4:forward(true,width);break;
            case 5:propose(1,false,true);break;
            case 6:propose(1,true,true);break;
            case 7:propose(1,false,false);break;
            case 8:propose(4,false,false);break;
            case 9:propose(BLOCK,false,false);break;
            case 10:propose(2,false,false);break;
            case 11:propose(3,false,false);break;
            default:throw runtime_error("invalid graph");
        }
    }
    void submit(int index){
        if(eager)dispatch(index);
        else HIP(hipGraphLaunch(graphs[index],stream));
    }
    // Previous draft keys are valid only up to the last target-confirmed
    // prefix. Recreate missing keys from the stored target residuals.
    int draft_cursor=0;
    void draft_keys(const vector<int>& ids,int pos,int count,int graph){
        Step s[BLOCK]{};
        if(pos<0||pos+count>MAXCTX||pos+count>=int(ids.size()))throw runtime_error("draft position");
        for(int i=0;i<count;i++){
            s[i].pos=pos+i;
            s[i].id=ids[pos+i+1];
        }
        HIP(hipMemcpyAsync(step,s,size_t(count)*sizeof(Step),hipMemcpyHostToDevice,stream));
        submit(graph);
        HIP(hipStreamSynchronize(stream));
    }
    void draft_chain(vector<int>& trial,int pos){
        Step s{};
        s.pos=pos-1;
        s.id=trial[pos];
        HIP(hipMemcpyAsync(step,&s,sizeof(s),hipMemcpyHostToDevice,stream));
        for(int j=0;j<width-1;j++){
            submit(j?6:5);
            chain<<<1,1,0,stream>>>(step,picks,proposals+j,remap,shortlist);
        }
        Pick results[4];
        HIP(hipMemcpyAsync(results,proposals,(width-1)*sizeof(Pick),hipMemcpyDeviceToHost,stream));
        HIP(hipStreamSynchronize(stream));
        for(int j=0;j<width-1;j++){
            auto p=results[j];
            if(p.id<0||p.id>=V||!std::isfinite(p.score))throw runtime_error("invalid proposal");
            trial.push_back(p.id);
        }
    }
    // Returns a guaranteed target token at the first mismatch or after all
    // proposals match. The caller never streams unverified tokens.
    int speculate(const vector<int>& ids,Pick *out){
        const int pos=int(ids.size())-1;
        while(draft_cursor<pos-1){
            int rest=pos-1-draft_cursor;
            int count=rest>=BLOCK?BLOCK:std::min(rest,4);
            int graph=count==BLOCK?9:count==4?8:count==1?7:count+8;
            draft_keys(ids,draft_cursor,count,graph);
            draft_cursor+=count;
        }
        vector<int> trial=ids;
        draft_chain(trial,pos);
        draft_cursor=pos;
        Step s[5]{};
        for(int j=0;j<width;j++)fill(s[j],trial,pos+j);
        HIP(hipMemcpyAsync(step,s,width*sizeof(Step),hipMemcpyHostToDevice,stream));
        submit(4);
        Pick host[5*256];
        HIP(hipMemcpyAsync(host,picks,width*256*sizeof(Pick),hipMemcpyDeviceToHost,stream));
        HIP(hipStreamSynchronize(stream));
        int used=0;
        for(int j=0;j<width;j++){
            Pick p=host[j*256];
            if(p.id<0||p.id>=V||!std::isfinite(p.score))throw runtime_error("invalid target");
            out[used++]=p;
            if(j+1==width||p.id!=trial[pos+1+j])break;
        }
        // Only recurrent history needs restoring. Causal attention cannot read
        // discarded positions and the next step overwrites them before use.
        commitDelta<<<dim3(A*128/256,30),256,0,stream>>>(state,rollback,used,used<width);
        return used;
    }
    void fill(Step& s,const vector<int>& ids,int pos){
        s.pos=pos;
        if(pos<0||pos>=MAXCTX)throw runtime_error("position");
        s.id=ids.at(pos);
        if(s.id<0||s.id>=V)throw runtime_error("invalid token");
        constexpr int END=248044;
        int prev=pos?ids[pos-1]:END;
        int before=pos>1&&prev!=END?ids[pos-2]:END;
        uint64_t hash=(uint64_t(s.id)*factors[0])^(uint64_t(prev)*factors[1]);
        for(int i=0;i<16;i++){
            if(i==8)hash^=uint64_t(before)*factors[2];
            size_t row=offsets[i]+hash%sizes[i];
            size_t stride=bf16?256:q8?136:72;
            std::memcpy(s.ple+i*stride,table.data+row*stride,stride);
        }
    }
    void prefill(const vector<int>& ids,int pos,int end){
        while(pos<end){
            int count=tiled?(end-pos>=BLOCK?BLOCK:end-pos>=4?4:1):1;
            evaluate(ids,pos,false,count);
            pos+=count;
        }
    }
    Pick evaluate(const vector<int>& ids,int pos,bool tail,int count=1){
        Step s[BLOCK]{};
        if((count!=1&&count!=4&&count!=BLOCK)||(tail&&count!=1))
            throw runtime_error("invalid token block");
        for(int i=0;i<count;i++)fill(s[i],ids,pos+i);
        HIP(hipMemcpyAsync(step,s,size_t(count)*sizeof(Step),hipMemcpyHostToDevice,stream));
        submit(count==BLOCK?3:count==4?2:int(tail));
        Pick pick{};
        if(tail)HIP(hipMemcpyAsync(&pick,picks,sizeof(pick),hipMemcpyDeviceToHost,stream));
        HIP(hipStreamSynchronize(stream));
        if(tail&&(!std::isfinite(pick.score)||pick.id<0||pick.id>=V))throw runtime_error("invalid logits");
        return pick;
    }
    // Each entry represents a full causal state *before* an input token.
    // Reuse is exact, including role markers and the system instruction.
    struct Checkpoint {
        vector<int> ids;
        float *snapshot=nullptr;
        uint64_t stamp=0;
    };
    Checkpoint slots[4];
    uint64_t tick=0;
    bool checkpoints=true;
    int restore(const vector<int>& ids,int lower){
        Checkpoint *found=nullptr;
        if(checkpoints)for(auto &slot:slots){
            const auto &key=slot.ids;
            if(key.size()>size_t(lower)&&key.size()<ids.size()&&
               std::equal(key.begin(),key.end(),ids.begin())){
                found=&slot;
                lower=int(key.size());
            }
        }
        if(found){
            found->stamp=++tick;
            HIP(hipMemcpyAsync(state,found->snapshot,STATE*sizeof(float),hipMemcpyDeviceToDevice,stream));
        }else HIP(hipMemcpyAsync(state,backup,STATE*sizeof(float),hipMemcpyDeviceToDevice,stream));
        return lower;
    }
    void read_prompt(const vector<int>& ids,int pos,int end,int system){
        // Bound memory use for interleaved instructions and short conversations.
        while(checkpoints&&end-pos>=32){
            int span=pos-system>=128?96:32;
            if(end-pos<span)break;
            prefill(ids,pos,pos+span);
            pos+=span;
            auto &slot=*std::min_element(slots,slots+4,[](auto &a,auto &b){return a.stamp<b.stamp;});
            if(!slot.snapshot)slot.snapshot=mem.get<float>(STATE);
            HIP(hipMemcpyAsync(slot.snapshot,state,STATE*sizeof(float),hipMemcpyDeviceToDevice,stream));
            slot.ids.assign(ids.begin(),ids.begin()+pos);
            slot.stamp=++tick;
        }
        prefill(ids,pos,end);
    }
    void complete(const Tokenizer& tok,const vector<int>& sys,vector<int> ids,int limit,bool quiet){
        bool warm=cached==sys;
        const double start=now();
        int resume=int(sys.size());
        if(warm)resume=restore(ids,resume);
        else{
            for(auto &slot:slots){slot.ids.clear();slot.stamp=0;}
            HIP(hipMemsetAsync(state,0,STATE*4,stream));
            prefill(ids,0,int(sys.size()));
            HIP(hipMemcpyAsync(backup,state,STATE*4,hipMemcpyDeviceToDevice,stream));
            cached=sys;
        }
        int input=ids.size();
        read_prompt(ids,resume,input-1,int(sys.size()));
        int n=0,eos=0;
        double first=0;
        int accepted=0,drafted=0,cooldown=0;
        draft_cursor=0;
        while(n<limit&&!eos){
            Pick out[5];
            int emit=1;
            if(spec&&n>0&&limit-n>=width&&cooldown==0){
                emit=speculate(ids,out);
                accepted+=emit-1;
                drafted+=width-1;
                if(emit==1&&accepted*2<drafted)cooldown=3;
                // Cut off speculative overhead on low-agreement prose.
                if(drafted>=15&&accepted*3<drafted)cooldown=limit;
            }else{
                out[0]=evaluate(ids,ids.size()-1,true);
                if(cooldown)cooldown--;
            }
            if(!n)first=now();
            for(int j=0;j<emit;j++){
                Pick pick=out[j];
                if(trace)std::fprintf(stderr,"id %d\n",pick.id);
                if(tok.eos(pick.id)){eos=1;break;}
                if(!quiet){
                    std::printf("T 0 ");
                    for(unsigned char ch:tok.piece(pick.id))std::printf("%02x",ch);
                    std::puts("");std::fflush(stdout);
                }
                n++;
                ids.push_back(pick.id);
            }
        }
        double end=now(),dt=end-start;
        size_t used=warm?size_t(resume):0;
        std::printf("M {\"lanes\":1,\"prefix\":%zu,\"warm\":%d,\"evaluated\":%zu,\"reused\":%zu,"
                    "\"drafted\":%d,\"accepted\":%d,\"tokens\":%d,\"gpu_samples\":%d,\"ttft_ms\":%.3f,\"wall_ms\":%.3f,"
                    "\"decode_tps\":%.3f,\"total_tps\":%.3f,\"streams\":[{\"n\":%d,\"eos\":%d,\"tps\":%.3f}]}\n",
                    sys.size(),int(warm),input-used,used,drafted,accepted,n,n+eos,1000*(first-start),1000*dt,
                    n>1?(n-1)/(end-first):0,n/dt,n,eos,n/dt);
        std::fflush(stdout);
    }
};
static bool read(string& s){
    s.clear();
    int ch=0;
    while((ch=std::cin.get())!=EOF&&ch!='\n'){
        if(!ch || s.size()>=262143)throw runtime_error("invalid or oversized line");
        s.push_back(char(ch));
    }
    if(!s.empty()&&s.back()=='\r')s.pop_back();
    if(s.find("<|")!=string::npos||s.find("<think>")!=string::npos||s.find("</think>")!=string::npos)
        throw runtime_error("control token in prompt");
    return ch!=EOF||!s.empty();
}
// --chat receives a bounded request per line: output budget and hex UTF-8
// fields (system, user, [assistant, user]...). Only the worker assigns roles.
static int nibble(char c){
    if(c>='0'&&c<='9')return c-'0';
    if(c>='a'&&c<='f')return 10+c-'a';
    throw std::invalid_argument("hex");
}
static void chat(Decoder& d,const Tokenizer& tok,const string& line,int ctx,int maxout) {
    std::istringstream input(line);
    int limit=0;
    vector<int> sys,ids;
    try{
        string hex,turns;
        if(!(input>>limit)||limit<1||limit>maxout)throw std::invalid_argument("output");
        int count=0;
        while(input>>hex){
            if(count>=18||hex.size()%2||hex.size()>8192)throw std::invalid_argument("field");
            string txt;
            for(size_t j=0;j<hex.size();j+=2){
                int c=16*nibble(hex[j])+nibble(hex[j+1]);
                if(!c)throw std::invalid_argument("NUL");
                txt+=char(c);
            }
            for(int id:tok.encode(txt))
                if(id>=248044&&id<=248076)throw std::invalid_argument("control token");
            if(!count)sys=tok.encode("<|im_start|>system\n"+txt+"<|im_end|>\n");
            else {
                turns+=count%2?"<|im_start|>user\n":"<|im_start|>assistant\n";
                turns+=txt+"<|im_end|>\n";
            }
            count++;
        }
        if(count<2||count%2)throw std::invalid_argument("roles");
        auto text=tok.encode(turns+"<|im_start|>assistant\n<think>\n\n</think>\n\n");
        if(sys.size()+text.size()+limit>size_t(ctx))throw std::invalid_argument("context");
        ids=sys;
        ids.insert(ids.end(),text.begin(),text.end());
    }catch(const std::invalid_argument&){
        std::puts("E input");std::fflush(stdout);return;
    }
    d.complete(tok,sys,ids,limit,false);
}
// Single-user text template from the Qwen4 GGUF, high reasoning effort.
// The caller supplies one output budget and one plain user message per line.
static void userOnly(Decoder& d,const Tokenizer& tok,int ctx,int maxout,bool quiet){
    auto sys=tok.encode("<|im_start|>system\nReasoning effort is set to high.<|im_end|>\n");
    string line;
    while(read(line)){
        auto sep=line.find(' ');
        if(!sep||sep==string::npos||sep+1>=line.size())throw runtime_error("expected budget and user text");
        size_t used=0;
        int limit=std::stoi(line.substr(0,sep),&used);
        if(used!=sep||limit<1||limit>maxout)throw runtime_error("invalid user budget");
        auto user=tok.encode("<|im_start|>user\n"+line.substr(sep+1)+"<|im_end|>\n<|im_start|>assistant\n<think>");
        if(user.empty()||sys.size()+user.size()+limit>size_t(ctx))throw runtime_error("context limit");
        auto ids=sys;
        ids.insert(ids.end(),user.begin(),user.end());
        d.complete(tok,sys,ids,limit,quiet);
    }
}
static vector<int> read_vocab(const string& path){
    std::ifstream in(path);
    if(!in)throw runtime_error("draft vocabulary unavailable");
    vector<int> ids;
    vector<bool> seen(V,false);
    string entry;
    while(in>>entry){
        if(ids.size()>=SHORTLIST||entry.size()>6||entry.find_first_not_of("0123456789")!=string::npos)
            throw runtime_error("invalid draft vocabulary");
        int token=std::stoi(entry);
        if(token>=V||seen[token]||(token>=248044&&token<=248076))
            throw runtime_error("invalid draft ID");
        seen[token]=true;
        ids.push_back(token);
    }
    if(!in.eof()||ids.empty()||ids.size()%1024)throw runtime_error("draft size must be a multiple of 1024");
    return ids;
}
static int app(int argc,char** argv){
    if(argc<2)throw runtime_error("usage: jarvis-hip MODEL.gguf [--tokens 96] [--ctx 512] [--int8] [--mtp | --draft 1..4] [--draft-vocab FILE] [--draft-q4 head|block|all] [--no-fusion] [--eager] [--chat | --user-only] [--serial] [--no-checkpoints]");
    vector<int> vocab;
    string draft4;
    int ctx=512,limit=96,mtp=0;
    bool fusion=true,plain=false,quiet=false,variable=false,eager=false,fast=false,multi=false,serial=false,reuse=true,trace=false;
    for(int i=2;i<argc;i++){
        string a=argv[i];
        if(a=="--variable")variable=true;
        else if(a=="--no-checkpoints")reuse=false;
        else if(a=="--mtp"&&!mtp)mtp=3;
        else if(a=="--trace-ids")trace=true;
        else if(a=="--draft-vocab"&&i+1<argc&&vocab.empty())vocab=read_vocab(argv[++i]);
        else if(a=="--draft-q4"&&i+1<argc&&draft4.empty()){
            draft4=argv[++i];
            if(draft4!="head"&&draft4!="block"&&draft4!="all")throw runtime_error("expected head, block or all");
        }
        else if(a=="--no-fusion")fusion=false;
        else if(a=="--serial")serial=true;
        else if(a=="--chat")multi=true;
        else if(a=="--user-only")plain=true;
        else if(a=="--quiet")quiet=true;
        else if(a=="--int8")fast=true;
        else if(a=="--eager")eager=true;
        else if(a=="--lazy"||a=="--gpu-sample")continue;
        else if((a=="--lanes"||a=="--ctx"||a=="--draft"||a=="--tokens")&&i+1<argc){
            string val=argv[++i];size_t end;
            int k=std::stoi(val,&end);
            if(end!=val.size()||k<=0)throw runtime_error("invalid option");
            if(a=="--draft"){
                if(k>4||mtp)throw runtime_error("expected one draft width in 1..4");
                mtp=k;
            }
            else if(a=="--ctx")ctx=k;
            else if(a=="--tokens")limit=k;
            else if(k!=1)throw runtime_error("single lane only");
        }else throw runtime_error("unknown option");
    }
    if(ctx>MAXCTX||limit>=ctx)throw runtime_error("context budget");
    if((multi&&(variable||quiet))||(plain&&(multi||variable)))throw runtime_error("incompatible protocol");
    if(!vocab.empty()&&!mtp)throw runtime_error("draft vocabulary needs MTP");
    double begin=now();
    GGUF file(argv[1]);
    Tokenizer tok(file);
    Decoder d(file,eager,fast,mtp,vocab,draft4,fusion);
    d.trace=trace;
    d.tiled=!serial;
    d.checkpoints=reuse;
    std::printf("R {\"lanes\":1,\"vocab\":%d,\"load_ms\":%.2f,\"weights\":%zu,\"backend\":\"hip-gfx1151\"}\n",
                V,(now()-begin)*1000,d.model_bytes);
    std::fflush(stdout);
    string s;
    if(plain){userOnly(d,tok,ctx,limit,quiet);return 0;}
    if(multi){
        while(read(s))chat(d,tok,s,ctx,limit);
        return 0;
    }
    if(!read(s))throw runtime_error("system line required");
    auto sys=tok.encode("<|im_start|>system\n"+s+"<|im_end|>\n");
    while(read(s)){
        if(variable&&(s!="@1"||!read(s)))throw runtime_error("expected @1 and a request");
        auto user=tok.encode("<|im_start|>user\n"+s+"<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n");
        if(user.empty()||sys.size()+user.size()+limit>size_t(ctx))throw runtime_error("context limit");
        vector<int> ids=sys;
        ids.insert(ids.end(),user.begin(),user.end());
        d.complete(tok,sys,ids,limit,quiet);
    }
    return 0;
}
} // namespace rdna
int main(int argc,char**argv){
    try{return rdna::app(argc,argv);}
    catch(const std::exception& e){std::fprintf(stderr,"jarvis-hip: %s\n",e.what());return 2;}
}
