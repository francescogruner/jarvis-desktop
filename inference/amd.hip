// Qwen4 35B-A3B short-context text inference, one private session per process.
#include "gguf.hpp"
#include "tokenizer.hpp"
#include "amd_ops.hpp"
#include <chrono>
#include <sstream>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <unordered_map>
#include <vector>
#include <sys/mman.h>
#include <thread>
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
    hipGraphExec_t graphs[4]{};
    int batch=1;
    bool tiled=true;
    bool eager,fast;
    Byte* staging;
    Quant* quant;
    Step *step;
    Pick *picks;
    Routes *rt;
    static constexpr int STATE=30*(A*128+3*N)+9*N+10*MAXCTX*1024;
    float *state,*backup,*h,*xn,*lo,*gate,*x,*y,*qkv,*att,*buf,*g,*prob,*proj,*logits;
    string prefix;
    vector<int> cached;
    size_t model_bytes=0;

    Decoder(const GGUF& f,bool eager_mode,bool fast_mode):file(f),table(f.at("per_layer_token_embd.weight")),
        factors(f.ints("qwen4exp.ple.layer_multipliers")),offsets(f.ints("qwen4exp.ple.head_offsets")),
        sizes(f.ints("qwen4exp.ple.head_vocab_sizes")),eager(eager_mode),fast(fast_mode){
        hipDeviceProp_t prop{};
        HIP(hipGetDeviceProperties(&prop,0));
        if(prop.warpSize!=32 || string(prop.gcnArchName).find("gfx1151")!=0)
            throw runtime_error("this build requires gfx1151 wave32");
        if(f.str("general.architecture")!="qwen4exp" || table.type!=IQNL ||
           table.shape.size()!=2 || table.shape[0]!=128 || factors.size()!=3 ||
           offsets.size()!=16 || sizes.size()!=16)throw runtime_error("unsupported Qwen4 PLE");
        for(int i=0;i<16;i++)
            if(offsets[i]<0||sizes[i]<1||uint64_t(offsets[i])+uint64_t(sizes[i])>table.shape[1])
                throw runtime_error("bad PLE metadata");
        size_t free_bytes,total;
        HIP(hipMemGetInfo(&free_bytes,&total));
        if(free_bytes<(uint64_t(26)<<30))throw runtime_error("insufficient free device memory");
        auto begin=uintptr_t(table.data)&~uintptr_t(4095);
        madvise((void*)begin,table.bytes+uintptr_t(table.data)-begin,MADV_RANDOM);
        HIP(hipStreamCreateWithFlags(&stream,hipStreamNonBlocking));
        step=mem.get<Step>(BLOCK);
        staging=mem.get<Byte>(32u<<20);quant=mem.get<Quant>(8*BLOCK);
        picks=mem.get<Pick>(256);
        rt=mem.get<Routes>(BLOCK);
        state=mem.get<float>(STATE);backup=mem.get<float>(STATE);
        h=mem.get<float>(STRIDE*BLOCK);xn=mem.get<float>(STRIDE*BLOCK);lo=mem.get<float>(STRIDE*BLOCK);
        gate=mem.get<float>(STRIDE*BLOCK);x=mem.get<float>(STRIDE*BLOCK);y=mem.get<float>(STRIDE*BLOCK);
        qkv=mem.get<float>(STRIDE*BLOCK);att=mem.get<float>(STRIDE*BLOCK);buf=mem.get<float>(STRIDE*BLOCK);
        g=mem.get<float>(STRIDE*BLOCK);prob=mem.get<float>(STRIDE*BLOCK);
        proj=mem.get<float>(STRIDE*BLOCK);logits=mem.get<float>(V);
        HIP(hipMemset(step,0,sizeof(Step)));HIP(hipMemset(state,0,STATE*4));
        HIP(hipMemset(lo,0,288*4));
        HIP(hipDeviceSynchronize());
        // First pass uploads weights and validates every shape before capturing any graph.
        forward(true);
        HIP(hipStreamSynchronize(stream));
        HIP(hipGetLastError());
        if(!eager)for(int tail=0;tail<4;tail++){
            hipGraph_t graph=nullptr;
            HIP(hipStreamBeginCapture(stream,hipStreamCaptureModeThreadLocal));
            forward(tail==1,tail==3?BLOCK:tail==2?4:1);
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
        model_bytes+=t.bytes;
        if(model_bytes>(uint64_t(24)<<30))throw runtime_error("weight budget");
        auto p=mem.get<Byte>(t.bytes);
        // Upload in small chunks so that the mmap can be reclaimed under pressure.
        if(reorder){
            size_t groups=t.bytes/34;
            // Each upload covers a multiple of 32-value blocks.
            for(size_t base=0;base<groups;base+=1u<<19){
                int num=int(std::min<size_t>(1u<<19,groups-base));
                HIP(hipMemcpyAsync(staging,t.data+34*base,34*num,hipMemcpyHostToDevice,stream));
                repack8<<<(num*16+255)/256,256,0,stream>>>(
                  reinterpret_cast<const uint16_t*>(staging),reinterpret_cast<uint16_t*>(p)+base,num,
                  groups-base+base*16);
                HIP(hipStreamSynchronize(stream));
            }
        }else{
            constexpr size_t step_bytes=8u<<20;
            for(size_t off=0;off<t.bytes;off+=step_bytes)
                HIP(hipMemcpy(p+off,t.data+off,std::min(step_bytes,t.bytes-off),hipMemcpyHostToDevice));
        }
        gpu.emplace(key,p);
        return p;
    }
    const float *f32(const string& name,Dim shape){
        return reinterpret_cast<const float*>(weight(name,F32,shape));
    }
    template<int T=Q8> void mv(const string& name,const float *src,float *dst,unsigned n,unsigned rows,bool vector=false){
        auto w=weight(name,T,vector?Dim{n}:Dim{n,rows},T==Q8);
        if constexpr(T==Q8){
            if(fast&&n>=512)quant8<<<dim3(n/512,1,batch),128,0,stream>>>(quant,src);
            if(n==256)mat8<256,false><<<dim3(rows/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
            else if(n==2048)packed<2048>(w,src,dst,rows);
            else if(n==4096)packed<4096>(w,src,dst,rows);
            else if(n==8192){
                if(fast)splitHC<<<dim3(rows,1,batch),256,0,stream>>>(w,quant,dst,rows);
                else packed<8192>(w,src,dst,rows);
            }
            else throw runtime_error("unsupported Q8 dimension");
        }else gemv<T><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,dst,n,rows);
    }
    template<int D> void packed(const Byte* w,const float* src,float* dst,int rows){
        if(fast&&batch>=4)fourQ8<D><<<dim3((rows+3)/4,1,batch/4),128,0,stream>>>(w,quant,dst,rows);
        else if(fast)mat8<D,true><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
        else mat8<D,false><<<dim3((rows+3)/4,1,batch),128,0,stream>>>(w,src,quant,dst,rows);
    }
    void mix4(const string& key,bool last=false){
        norm4<<<dim3(4,1,batch),256,0,stream>>>(xn,h,f32(key+"norm.weight",{N}));
        mv(key+(last?"down.weight":"down_inject.weight"),xn,lo,N,last?256:260);
        if(!fast)hcLow<<<dim3(1,1,batch),288,0,stream>>>(lo);
        mv(key+"up.weight",lo,gate,256,N);
        mix<<<dim3(8,1,batch),256,0,stream>>>(x,xn,gate);
    }
    template<int T,bool DOWN> void expert(){
        constexpr unsigned n=DOWN?512:H,m=DOWN?H:512;
        string stem=DOWN?"ffn_down":"ffn_gate";
        const Byte *w=weight(stem+"_exps.weight",T,{n,m,256});
        const Byte *sw=weight(stem+"_shexp.weight",Q8,{n,m});
        const Byte *u=DOWN?nullptr:weight("ffn_up_exps.weight",T,{n,m,256});
        const Byte *su=DOWN?nullptr:weight("ffn_up_shexp.weight",Q8,{n,m});
        if(fast){
            if constexpr(DOWN)quantRoutes<<<dim3(8,1,batch),128,0,stream>>>(quant,buf);
            else quant8<<<dim3(4,1,batch),128,0,stream>>>(quant,x);
        }
        experts<T,DOWN><<<dim3(m/4,9,batch),128,0,stream>>>(w,u,sw,su,DOWN?buf:x,DOWN?proj:buf,rt,fast?quant:nullptr);
    }
    void moe(){
        routerDot<<<dim3(257,1,batch),128,0,stream>>>(f32("ffn_gate_inp.weight",{H,256}),
            f32("ffn_gate_inp_shexp.weight",{H}),x,g);
        select8<<<dim3(1,1,batch),256,0,stream>>>(g,rt);
        switch(file.at(prefix+"ffn_gate_exps.weight").type){
            case IQXS:expert<IQXS,false>();break;
            case Q4K:expert<Q4K,false>();break;
            case Q5K:expert<Q5K,false>();break;
            default:throw runtime_error("unsupported expert format");
        }
        switch(file.at(prefix+"ffn_down_exps.weight").type){
            case Q5K:expert<Q5K,true>();break;
            case Q6K:expert<Q6K,true>();break;
            default:throw runtime_error("unsupported expert down format");
        }
        combineExperts<<<dim3(8,1,batch),256,0,stream>>>(h,proj,rt,g+256,lo+256);
    }
    void forward(bool tail,int width=1){
        batch=width;
        prefix="";
        embed<<<dim3(8,1,batch),256,0,stream>>>(weight("token_embd.weight",Q5K,{H,V}),step,h,y);
        float *hist=state,*ssm=hist+9*N,*kv=ssm+30*(A*128+3*N);
        for(int layer=0;layer<40;layer++){
            prefix="blk."+std::to_string(layer)+".";
            if(layer==1){
                // The embedding from step must survive layer 0. Keep it in y.
                mv<BF16>("ple_key.weight",y,gate,H,N);
                mv<BF16>("ple_value.weight",y,x,H,H);
                norm4<<<dim3(4,1,batch),256,0,stream>>>(gate,gate,f32("ple_norm_key.weight",{N}));
                norm4<<<dim3(4,1,batch),256,0,stream>>>(xn,h,f32("ple_norm_query.weight",{N}));
                pleValue<<<dim3(4,1,batch),256,0,stream>>>(buf,gate,xn,x);
                norm4<<<dim3(4,1,batch),256,0,stream>>>(xn,buf,f32("ple_norm_conv.weight",{N}));
                auto conv=reinterpret_cast<const __half*>(weight("ple_conv1d.weight",F16,{4,N}));
                pleConv<<<32,256,0,stream>>>(h,buf,xn,hist,conv,step,batch);
            }
            mix4("hc_attn_");
            if(layer%4!=3){
                mv("attn_qkv_gate.weight",x,qkv,H,3*A);
                mv("ssm_beta_alpha.weight",x,g,H,64);
                temporal<<<64,128,0,stream>>>(qkv,ssm,f32("ssm_conv1d.weight",{4,N}),g,
                    f32("ssm_a",{32}),f32("ssm_dt.bias",{32}),g+64,batch);
                delta<<<A/4,128,0,stream>>>(ssm+3*N,qkv,g+64,att,batch);
                headGate<<<dim3(32,1,batch),128,0,stream>>>(att,qkv+N,f32("ssm_norm.weight",{128}));
                ssm+=3*N+A*128;
                mv("ssm_out.weight",att,buf,A,H);
            }else{
                mv("attn_q.weight",x,qkv,H,N);
                mv("attn_k.weight",x,qkv+N,H,512);
                mv("attn_v.weight",x,qkv+N+512,H,512);
                rope<<<dim3(18,1,batch),256,0,stream>>>(qkv,qkv+N,qkv+N+512,kv,
                     f32("attn_q_norm.weight",{256}),f32("attn_k_norm.weight",{256}),step);
                scores<<<dim3(MAXCTX/4,16,batch),128,0,stream>>>(qkv,kv,prob,step);
                attend<<<dim3(16,1,batch),256,0,stream>>>(att,qkv,kv,prob,step);
                kv+=MAXCTX*1024;
                mv("attn_output.weight",att,buf,A,H);
            }
            inject4<<<dim3(8,1,batch),256,0,stream>>>(h,buf,lo+256);
            mix4("hc_ffn_");
            moe();
        }
        if(tail){
            prefix="";
            mix4("output_hc_",true);
            mv("output.weight",x,logits,H,V);
            maxima<<<(V+1023)/1024,256,0,stream>>>(logits,picks);
            winner<<<1,256,0,stream>>>(picks);
        }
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
            std::memcpy(s.ple+i*72,table.data+row*72,72);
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
        Step s[BLOCK];
        if((count!=1&&count!=4&&count!=BLOCK)||(tail&&count!=1))
            throw runtime_error("invalid token block");
        for(int i=0;i<count;i++)fill(s[i],ids,pos+i);
        HIP(hipMemcpyAsync(step,s,size_t(count)*sizeof(Step),hipMemcpyHostToDevice,stream));
        if(eager)forward(tail,count);
        else HIP(hipGraphLaunch(graphs[count==BLOCK?3:count==4?2:int(tail)],stream));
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
        for(int i=0;i<limit;i++){
            Pick pick=evaluate(ids,ids.size()-1,true);
            if(!i)first=now();
            if(tok.eos(pick.id)){eos=1;break;}
            if(!quiet){
                std::printf("T 0 ");
                for(unsigned char ch:tok.piece(pick.id))std::printf("%02x",ch);
                std::puts("");std::fflush(stdout);
            }
            n++;
            ids.push_back(pick.id);
        }
        double end=now(),dt=end-start;
        size_t used=warm?size_t(resume):0;
        std::printf("M {\"lanes\":1,\"prefix\":%zu,\"warm\":%d,\"evaluated\":%zu,\"reused\":%zu,"
                    "\"tokens\":%d,\"gpu_samples\":%d,\"ttft_ms\":%.3f,\"wall_ms\":%.3f,"
                    "\"decode_tps\":%.3f,\"total_tps\":%.3f,\"streams\":[{\"n\":%d,\"eos\":%d,\"tps\":%.3f}]}\n",
                    sys.size(),int(warm),input-used,used,n,n+eos,1000*(first-start),1000*dt,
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
static int app(int argc,char** argv){
    if(argc<2)throw runtime_error("usage: jarvis-hip MODEL.gguf [--tokens 96] [--ctx 512] [--int8] [--eager] [--chat] [--serial] [--no-checkpoints]");
    int ctx=512,limit=96;
    bool quiet=false,variable=false,eager=false,fast=false,multi=false,serial=false,reuse=true;
    for(int i=2;i<argc;i++){
        string a=argv[i];
        if(a=="--variable")variable=true;
        else if(a=="--no-checkpoints")reuse=false;
        else if(a=="--serial")serial=true;
        else if(a=="--chat")multi=true;
        else if(a=="--quiet")quiet=true;
        else if(a=="--int8")fast=true;
        else if(a=="--eager")eager=true;
        else if(a=="--lazy"||a=="--gpu-sample")continue;
        else if((a=="--lanes"||a=="--ctx"||a=="--tokens")&&i+1<argc){
            string val=argv[++i];size_t end;
            int k=std::stoi(val,&end);
            if(end!=val.size()||k<=0)throw runtime_error("invalid option");
            if(a=="--ctx")ctx=k;
            else if(a=="--tokens")limit=k;
            else if(k!=1)throw runtime_error("single lane only");
        }else throw runtime_error("unknown option");
    }
    if(ctx>MAXCTX||limit>=ctx)throw runtime_error("context budget");
    if(multi&&(variable||quiet))throw runtime_error("incompatible protocol");
    double begin=now();
    GGUF file(argv[1]);
    Tokenizer tok(file);
    Decoder d(file,eager,fast);
    d.tiled=!serial;
    d.checkpoints=reuse;
    std::printf("R {\"lanes\":1,\"vocab\":%d,\"load_ms\":%.2f,\"weights\":%zu,\"backend\":\"hip-gfx1151\"}\n",
                V,(now()-begin)*1000,d.model_bytes);
    std::fflush(stdout);
    string s;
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
