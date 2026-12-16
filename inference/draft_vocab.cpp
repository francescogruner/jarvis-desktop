// Build an optional draft-only shortlist from an independent, public UTF-8 corpus.
// Never include benchmark prompts, user data or generated answers in that corpus.
#include "tokenizer.hpp"
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <numeric>
#include <string>
#include <vector>

int main(int argc,char **argv){
    try{
        if(argc!=3)throw std::runtime_error("usage: draft_vocab MODEL.gguf SIZE < corpus.txt > vocab.txt");
        std::size_t end=0;
        int n=std::stoi(argv[2],&end);
        if(end!=std::string(argv[2]).size()||n<1024||n>32768||n%1024)
            throw std::runtime_error("use a multiple of 1024 between 1024 and 32768");
        Tokenizer tok{GGUF(argv[1])};
        std::vector<std::uint64_t> freq(248320);
        std::string line;
        std::uint64_t count=0;
        while(std::getline(std::cin,line)){
            if(line.size()>1048576)throw std::runtime_error("corpus line too long");
            for(int id:tok.encode(line+"\n")){
                if(id>=248044&&id<=248076)continue;
                freq.at(id)++;
                count++;
            }
        }
        if(!count||!std::cin.eof())throw std::runtime_error("empty or incomplete corpus");
        std::vector<int> ids;
        for(int i=0;i<int(freq.size());i++)if(i<248044||i>248076)ids.push_back(i);
        std::partial_sort(ids.begin(),ids.begin()+n,ids.end(),[&](int a,int b){
            if((a<256)!=(b<256))return a<256;
            return freq[a]==freq[b]?a<b:freq[a]>freq[b];
        });
        std::uint64_t hits=0;
        for(int i=0;i<n;i++){
            hits+=freq[ids[i]];
            std::cout<<ids[i]<<'\n';
        }
        std::cerr<<"corpus tokens "<<count<<", in shortlist "<<hits<<"\n";
        if(!std::cout)throw std::runtime_error("write error");
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 2;}
}
