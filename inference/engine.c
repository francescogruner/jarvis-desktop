/* Jarvis inference worker. Persistent GGUF model, one private prefix per process.
 * Input: system line once, then groups of N distinct user lines. No sockets.
 * Output: T lane hex(utf8 bytes), M JSON metrics, R JSON load information.
 * Each group uses a clean branch of the same immutable prefix. */
#define _POSIX_C_SOURCE 200809L
#include <llama.h>
#include <ggml-backend.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <errno.h>
#ifdef _WIN32
#include <windows.h>
static double now(void) {
    LARGE_INTEGER f, t;
    QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t);
    return (double)t.QuadPart / (double)f.QuadPart;
}
#else
#include <time.h>
static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}
#endif
enum { MAX_LANES=128, CHUNK=512, LINE=262144 };
typedef struct {
    llama_token *in, last;
    int n, used, out, eos;
    double end;
} Lane;
typedef struct {
    llama_token *tokens;
    int count, ready;
    uint64_t stamp;
} Prefix;
typedef struct {
    struct llama_context *ctx;
    const struct llama_vocab *vocab;
    struct llama_batch batch;
    struct llama_sampler_seq_config sampler[MAX_LANES];
    Lane lanes[MAX_LANES];
    int width, limit, capacity, tokens, prefix_n, plain, reuse, gpu_sample, split_last, warm, quiet;
    llama_token *prefix;
    Prefix slots[16];
    int budget, slot, evictions;
    uint64_t tick;
} Worker;

static void fail(const char *msg) {
    fprintf(stderr,"engine: %s\n",msg); exit(2);
}
static int number(const char *s,int min,int max) {
    char *end=NULL;
    errno=0;
    long n=strtol(s,&end,10);
    if(errno || end==s || *end || n<min || n>max)fail("invalid number");
    return (int)n;
}
static void *alloc(size_t n, size_t size) {
    void *p=calloc(n,size);
    if(!p)fail("out of memory");
    return p;
}
static int read_line(char *s) {
    int c, n=0;
    while((c=fgetc(stdin))!=EOF && c!='\n'){
        if(!c || n>=LINE-1)fail("NUL or oversized input");
        s[n++]=(char)c;
    }
    if(ferror(stdin))fail("stdin");
    if(!n && c==EOF)return 0;
    if(n && s[n-1]=='\r')n--;
    s[n]=0;
    if(strstr(s,"<|") || strstr(s,"<think>") || strstr(s,"</think>"))fail("special token in input");
    return 1;
}
static int encode(Worker *w,const char *s,int system,llama_token *dst) {
    char *fmt=alloc(LINE+256,1);
    /* ChatML text only. Keep the system/user boundary on a special token. */
    const char *tpl=system?"<|im_start|>system\n%s<|im_end|>\n":
        w->plain?"<|im_start|>user\n%s<|im_end|>\n<|im_start|>assistant\n":
        "<|im_start|>user\n%s<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n";
    int n=snprintf(fmt,LINE+256,tpl,s);
    if(n<0 || n>=LINE+256)fail("format");
    int count=llama_tokenize(w->vocab,fmt,n,dst,w->capacity,system!=0,true);
    free(fmt);
    if(count<=0)fail("tokenization or context limit");
    return count;
}
/* Keys are complete system token arrays, never a hash or a user turn.
 * Budget is in sequences, included up front in the context reservation. */
static void select_prefix(Worker *w,const char *system) {
    int n=encode(w,system,1,w->prefix);
    int ix=0, hit=0;
    for(int i=0;i<w->budget;i++){
        Prefix *p=w->slots+i;
        if(p->count==n && !memcmp(p->tokens,w->prefix,(size_t)n*sizeof(llama_token))){
            ix=i;hit=1;break;
        }
        if(p->stamp<w->slots[ix].stamp)ix=i;
    }
    Prefix *p=w->slots+ix;
    if(!hit){
        if(p->ready){
            if(!llama_memory_seq_rm(llama_get_memory(w->ctx),w->limit+ix,-1,-1))
                fail("cannot clear cached prefix");
            w->evictions++;
        }
        free(p->tokens);
        p->tokens=alloc(n,sizeof(llama_token));
        memcpy(p->tokens,w->prefix,(size_t)n*sizeof(llama_token));
        p->count=n;p->ready=0;
    }
    p->stamp=++w->tick;
    w->slot=ix;w->prefix_n=n;w->warm=p->ready;
}
static void add(Worker *w,int seq,int pos,llama_token tok,int output) {
    struct llama_batch *b=&w->batch;
    int i=b->n_tokens++;
    if(i>=CHUNK)fail("batch overflow");
    b->token[i]=tok; b->pos[i]=pos;
    b->n_seq_id[i]=1; b->seq_id[i][0]=seq; b->logits[i]=(int8_t)output;
}
static void run(Worker *w) {
    if(w->batch.n_tokens && llama_decode(w->ctx,w->batch)!=0)
        fail("decode failed; reduce lanes or increase context");
    w->batch.n_tokens=0;
}
static void prefill(Worker *w,int seq,const llama_token *p,int n,int pos) {
    for(int k=0;k<n;k++){
        add(w,seq,pos+k,p[k],0);
        if(w->batch.n_tokens==CHUNK)run(w);
    }
    run(w);
}
static void output(Worker *w,int i,llama_token token) {
    if(w->quiet)return;
    char buf[8192];
    int n=llama_token_to_piece(w->vocab,token,buf,(int)sizeof(buf),0,false);
    if(n<0)fail("invalid output token");
    printf("T %d ",i);
    for(int j=0;j<n;j++)printf("%02x",(unsigned char)buf[j]);
    putchar('\n');
}
/* Prefill suffix blocks of equal length together. Recurrent models require
 * equal lengths per sequence within a physical batch. Reserve a common
 * tail so the final prefill also produces the first logits for every lane. */
static void suffixes(Worker *w) {
    int tail=w->split_last?1:CHUNK/w->width;
    for(int i=0;i<w->width;i++)if(w->lanes[i].n<tail)tail=w->lanes[i].n;
    for(;;) {
        int count=0,take=CHUNK;
        for(int i=0;i<w->width;i++){
            Lane *s=w->lanes+i;
            int left=s->n-tail-s->used;
            if(left>0){ count++; if(take>left)take=left; }
        }
        if(!count)break;
        if(take>CHUNK/count)take=CHUNK/count;
        for(int i=0;i<w->width;i++){
            Lane *s=w->lanes+i;
            if(s->used==s->n-tail)continue;
            for(int j=0;j<take;j++){
                int k=s->used++;
                add(w,i,w->prefix_n+k,s->in[k],0);
            }
        }
        run(w);
    }
    for(int i=0;i<w->width;i++){
        Lane *s=w->lanes+i;
        for(int k=s->used;k<s->n;k++)
            add(w,i,w->prefix_n+k,s->in[k],k==s->n-1);
    }
    run(w);
}
static void group(Worker *w) {
    double start=now(), first=0;
    llama_memory_t mem=llama_get_memory(w->ctx);
    int input=0, total=0, gpu=0, done=0;
    for(int i=0;i<w->limit;i++) {
        llama_sampler_reset(w->sampler[i].sampler);
        if(!llama_memory_seq_rm(mem,i,-1,-1))fail("cannot clear branch");
        if(i<w->width)input+=w->lanes[i].n;
    }
    if(w->reuse){
        if(!w->warm)prefill(w,w->limit+w->slot,w->prefix,w->prefix_n,0);
        if(llama_memory_seq_pos_max(mem,w->limit+w->slot)!=w->prefix_n-1)fail("invalid shared state");
        for(int i=0;i<w->width;i++){
            llama_memory_seq_cp(mem,w->limit+w->slot,i,0,-1);
            if(llama_memory_seq_pos_max(mem,i)!=w->prefix_n-1)fail("branch copy failed");
        }
    }else{
        for(int i=0;i<w->width;i++)prefill(w,i,w->prefix,w->prefix_n,0);
    }
    suffixes(w);
    for(int step=0;step<w->tokens && done<w->width;step++){
        if(step){
            for(int i=0;i<w->width;i++) {
                Lane *s=w->lanes+i;
                if(!s->eos)add(w,i,w->prefix_n+s->n-1+step,s->last,1);
            }
            run(w);
        }
        /* Negative indices are relative to the compact output rows,
         * including when some lanes are finished or input lengths differ. */
        int row=done-w->width;
        for(int i=0;i<w->width;i++) {
            Lane *s=w->lanes+i;
            if(s->eos)continue;
            llama_token t=w->gpu_sample?llama_get_sampled_token_ith(w->ctx,row):LLAMA_TOKEN_NULL;
            if(t==LLAMA_TOKEN_NULL)t=llama_sampler_sample(w->sampler[i].sampler,w->ctx,row);
            else gpu++;
            row++;
            if(t<0 || t>=llama_vocab_n_tokens(w->vocab))fail("no valid token");
            if(llama_vocab_is_eog(w->vocab,t)) {s->eos=1;done++;s->end=now();continue;}
            output(w,i,t); s->last=t; s->out++; total++;
        }
        if(!w->quiet && fflush(stdout))fail("stdout");
        if(!step)first=now();
    }
    llama_synchronize(w->ctx);
    double end=now(), dt=end-start, decode=end-first;
    int saved=w->reuse?w->prefix_n*(w->width-1+w->warm):0;
    int next=0;
    for(int i=0;i<w->width;i++)if(w->lanes[i].out)next+=w->lanes[i].out-1;
    printf("M {\"evictions\":%d,\"lanes\":%d,\"prefix\":%d,\"evaluated\":%d,\"reused\":%d,\"warm\":%d,"
           "\"tokens\":%d,\"gpu_samples\":%d,\"ttft_ms\":%.3f,\"wall_ms\":%.3f,"
           "\"total_tps\":%.3f,\"decode_tps\":%.3f,\"streams\":[",
           w->evictions,w->width,w->prefix_n,input+w->prefix_n*w->width-saved,saved,w->warm,total,gpu,
           (first-start)*1000,dt*1000,dt>0?total/dt:0,decode>0?next/decode:0);
    for(int i=0;i<w->width;i++){
        Lane *s=w->lanes+i;
        double elapsed=(s->eos?s->end:end)-start;
        printf("%s{\"n\":%d,\"eos\":%d,\"tps\":%.3f}",i?",":"",s->out,s->eos,elapsed>0?s->out/elapsed:0);
    }
    puts("]}");fflush(stdout);
    w->slots[w->slot].ready=w->warm=w->reuse;
}
int main(int argc,char **argv) {
    if(argc<2){fprintf(stderr,"usage: engine MODEL.gguf [--lanes N] [--ctx N] [--tokens N] [--threads N] [--plain|--no-think] [--variable] [--prefixes N] [--lazy|--direct] [--split-last] [--gpu-sample] [--no-cache] [--quiet]\n");return 2;}
    Worker w={0}; int format=0, threads=4, variable=0, lazy=0, direct=0;
    w.width=1;w.budget=1;w.capacity=2048;w.tokens=96;w.reuse=1;
    for(int i=2;i<argc;i++){
        if(!strcmp(argv[i],"--gpu-sample"))w.gpu_sample=1;
        else if(!strcmp(argv[i],"--plain"))format=1;
        else if(!strcmp(argv[i],"--no-think"))format=2;
        else if(!strcmp(argv[i],"--split-last"))w.split_last=1;
        else if(!strcmp(argv[i],"--variable"))variable=1;
        else if(!strcmp(argv[i],"--lazy"))lazy=1;
        else if(!strcmp(argv[i],"--direct"))direct=1;
        else if(!strcmp(argv[i],"--quiet"))w.quiet=1;
        else if(!strcmp(argv[i],"--no-cache"))w.reuse=0;
        else if(i+1==argc)fail("missing argument");
        else if(!strcmp(argv[i],"--lanes"))w.width=number(argv[++i],1,MAX_LANES);
        else if(!strcmp(argv[i],"--prefixes"))w.budget=number(argv[++i],1,16);
        else if(!strcmp(argv[i],"--ctx"))w.capacity=number(argv[++i],128,131072);
        else if(!strcmp(argv[i],"--threads"))threads=number(argv[++i],1,128);
        else if(!strcmp(argv[i],"--tokens"))w.tokens=number(argv[++i],1,8192);
        else fail("unknown argument");
    }
    if(w.capacity*(w.width+w.budget)>262144 || w.tokens>=w.capacity)fail("context budget");
    w.limit=w.width;
    if(w.budget>1 && (!variable || !w.reuse))fail("multiple prefixes need --variable and cache");
    if(lazy && direct)fail("choose one load mode");
    double begin=now();
    ggml_backend_load_all();
    llama_backend_init();
    struct llama_model_params mp=llama_model_default_params();
    mp.n_gpu_layers=999;
    if(lazy){mp.load_mode=LLAMA_LOAD_MODE_MMAP;mp.lazy_mode=LLAMA_LAZY_MODE_ON;}
    if(direct){mp.load_mode=LLAMA_LOAD_MODE_DIRECT_IO;mp.lazy_mode=LLAMA_LAZY_MODE_OFF;}
    struct llama_model *m=llama_model_load_from_file(argv[1],mp);
    if(!m)fail("GGUF load");
    w.vocab=llama_model_get_vocab(m);
    /* Qwen2.5 and Next Instruct use plain ChatML. Never execute arbitrary Jinja. */
    const char *tpl=llama_model_chat_template(m,NULL);
    w.plain=format==1 || (!format && (!tpl || !strstr(tpl,"<think>")));
    struct llama_context_params cp=llama_context_default_params();
    cp.n_ctx=(uint32_t)(w.capacity*(w.width+w.budget));
    cp.n_seq_max=(uint32_t)(w.width+w.budget);cp.kv_unified=true;
    cp.n_batch=CHUNK;cp.n_ubatch=CHUNK;
    cp.n_threads=cp.n_threads_batch=threads;
    cp.flash_attn_type=LLAMA_FLASH_ATTN_TYPE_ENABLED;
    for(int i=0;i<w.width;i++){
        w.sampler[i].seq_id=i;
        w.sampler[i].sampler=llama_sampler_chain_init(llama_sampler_chain_default_params());
        llama_sampler_chain_add(w.sampler[i].sampler,llama_sampler_init_greedy());
    }
    if(w.gpu_sample){cp.samplers=w.sampler;cp.n_samplers=(size_t)w.width;}
    w.ctx=llama_init_from_model(m,cp);
    if(!w.ctx || !llama_get_memory(w.ctx))fail("context init");
    w.batch=llama_batch_init(CHUNK,0,1);
    w.batch.n_tokens=0;
    printf("R {\"plain\":%d,\"load_ms\":%.2f,\"lanes\":%d,\"vocab\":%d}\n",w.plain,(now()-begin)*1000,w.width,llama_vocab_n_tokens(w.vocab));fflush(stdout);
    char *line=alloc(LINE,1);
    w.prefix=alloc(w.capacity,sizeof(*w.prefix));
    if(!read_line(line))fail("system line required");
    select_prefix(&w,line);
    for(int i=0;i<w.width;i++)w.lanes[i].in=alloc(w.capacity,sizeof(llama_token));
    while(read_line(line)){
        if(variable){
            if(!strcmp(line,"@prefix")){
                if(!read_line(line))fail("missing system prompt");
                select_prefix(&w,line);
                continue;
            }
            if(line[0]!='@')fail("expected @count");
            w.width=number(line+1,1,w.limit);
            if(!read_line(line))fail("missing first prompt");
        }
        for(int i=0;i<w.width;i++){
            if(i && !read_line(line))fail("incomplete group");
            Lane *s=w.lanes+i;
            s->used=s->out=s->eos=0;s->end=0;
            s->n=encode(&w,line,0,s->in);
            if(s->n+w.prefix_n+w.tokens>w.capacity)fail("input plus output exceeds per-lane limit");
        }
        group(&w);
    }
    for(int i=0;i<w.limit;i++)free(w.lanes[i].in);
    for(int i=0;i<w.budget;i++)free(w.slots[i].tokens);
    free(w.prefix);free(line);
    llama_batch_free(w.batch);
    llama_free(w.ctx);
    for(int i=0;i<w.limit;i++)llama_sampler_free(w.sampler[i].sampler);
    llama_model_free(m);llama_backend_free();
    return 0;
}
