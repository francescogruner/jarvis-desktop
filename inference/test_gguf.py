"""Read-only GGUF v3 tests. Python 3, C++17 and no inference runtime.
Set CXX for a specific compiler. GGUF_MODEL optionally points at the first
shard of an existing local model. Tests do not fetch models or touch GPUs.
"""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

CHECK = r"""
#include "gguf.hpp"
#include <iostream>

static void check(bool valid) {
    if (!valid) throw std::logic_error("unexpected metadata or tensor value");
}
template<typename F> void must_fail(F test) {
    try { test(); } catch (const std::runtime_error &) {return;}
    throw std::logic_error("invalid field accepted");
}
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    const std::string mode(argv[1]);
    try {
        GGUF model(argv[2]);
        if (mode == "invalid") return 3;
        if (mode == "model") {
            check(!model.str("general.architecture").empty());
            check(!model.strings("tokenizer.ggml.tokens").empty());
            const auto &embedding = model.at("token_embd.weight");
            check(embedding.data && embedding.bytes && embedding.shape.size() == 2);
            std::cout << model.str("general.architecture") << " "
                      << embedding.shape[0] << " " << embedding.shape[1] << "\n";
            return 0;
        }
        check(model.has_key("ids") && !model.has_key("other"));
        check(model.str("general.architecture") == "qwen4exp");
        check(model.ints("ids") == std::vector<std::int64_t>({-4,0,32000}));
        check(model.ints("bool") == std::vector<std::int64_t>({1}));
        check(model.ints("negative") == std::vector<std::int64_t>({-99}));
        check(model.ints("flags") == std::vector<std::int64_t>({0,1,1}));
        check(model.ints("empty").empty());
        auto tokens=model.strings("tokenizer.ggml.tokens");
        check(tokens.size()==3 && tokens[0].empty() && tokens[1]==std::string("\0\xff",2));
        check(tokens[2]=="hello");
        check(!model.has("ids"));
        must_fail([&]{ model.at("missing"); });
        must_fail([&]{ model.ints("absent"); });
        must_fail([&]{ model.ints("too-big"); });
        must_fail([&]{ model.ints("nested"); });
        must_fail([&]{ model.ints("float"); });
        must_fail([&]{ model.str("ids"); });
        must_fail([&]{ model.strings("negative"); });
        const std::size_t widths[]={1024,512,512,272,144,176,210,136,144};
        const unsigned types[]={0,1,30,8,12,13,14,23,20};
        for (unsigned i=0;i<9;++i) {
            const auto name="weight."+std::to_string(i);
            check(model.has(name));
            const auto &t=model.at(name);
            check(t.type==types[i] && t.bytes==widths[i]*6);
            check(t.shape==std::vector<std::uint64_t>({256,2,3}));
            check(t.data[0]==i+1 && t.data[t.bytes-1]==i+1);
        }
    } catch (const std::runtime_error &e) {
        if (mode=="invalid") return 0;
        std::cerr << e.what() << "\n";
        return 4;
    }
}
"""


def u32(n): return struct.pack("<I", n)
def u64(n): return struct.pack("<Q", n)
def text(b): return u64(len(b))+b
def meta(k, t, b): return text(k.encode())+u32(t)+b
def array(t, n, data): return u32(t)+u64(n)+data
def pad(b, alignment): return b + bytes(-len(b) % alignment)


def descriptor(name, kind=0, shape=(256,2,3), offset=0):
    return text(name.encode())+u32(len(shape))+b"".join(map(u64,shape))+u32(kind)+u64(offset)


def document(kvs=(), tensors=(), data=b"", alignment=32):
    return pad(b"GGUF"+u32(3)+u64(len(tensors))+u64(len(kvs))+
               b"".join(kvs)+b"".join(tensors),alignment)+data


def shard(indices, index=0, count=1, total=9):
    entries=[
        meta("general.architecture",8,text(b"qwen4exp")),
        meta("general.alignment",4,u32(64)),
        meta("ids",9,array(3,3,struct.pack("<3h",-4,0,32000))),
        meta("negative",11,struct.pack("<q",-99)),
        meta("bool",7,b"\1"),meta("flags",9,array(7,3,b"\0\1\1")),
        meta("empty",9,array(5,0,b"")),
        meta("too-big",10,u64(2**64-1)),
        meta("nested",9,array(9,1,array(1,3,b"123"))),
        meta("float",6,b"\0"*4),
        meta("tokenizer.ggml.tokens",9,array(8,3,text(b"")+text(b"\0\xff")+text(b"hello"))),
    ] if index==0 else [meta("general.alignment",4,u32(64))]
    if count!=1:
        entries.extend([meta("split.no",2,struct.pack("<H",index)),
                        meta("split.count",2,struct.pack("<H",count)),
                        meta("split.tensors.count",5,u32(total))])
    data=b""
    desc=[]
    for i in indices:
        data=pad(data,64)
        t=(0,1,30,8,12,13,14,23,20)[i]
        desc.append(descriptor(f"weight.{i}",t,offset=len(data)))
        data+=bytes([i+1])*(1024,512,512,272,144,176,210,136,144)[i]*6
    # Deliberately put the metadata entries in reverse data order.
    return document(entries,desc[::-1],data,64)


class GGUFReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root=Path(tmp.name)
        probe=cls.root/"check.cpp"
        probe.write_text(CHECK,encoding="utf-8")
        cls.exe=cls.root/("check.exe" if os.name=="nt" else "check")
        compiler=os.environ.get("CXX","c++")
        subprocess.run([compiler,"-std=c++17","-Wall","-Wextra","-pedantic","-Werror",
                        *(['-static'] if os.name=="nt" else []),
                        "-I",str(Path(__file__).resolve().parent),probe,"-o",cls.exe],
                       cwd=cls.root,check=True,timeout=60)

    def verify(self, path, mode="valid"):
        subprocess.run([self.exe,mode,path],cwd=self.root,check=True,timeout=30)

    def test_complete(self):
        path=self.root/"one.gguf"
        path.write_bytes(shard(range(9)))
        self.verify(path)

    def test_split(self):
        first=self.root/"model-00001-of-00002.gguf"
        last=self.root/"model-00002-of-00002.gguf"
        first.write_bytes(shard(range(4),0,2))
        self.verify(first,"invalid")
        last.write_bytes(shard(range(4,9),1,2))
        self.verify(first)
        self.verify(last,"invalid")
        for bad in [shard(range(4,9),0,2),shard(range(4,9),1,3),
                    shard(range(4,9),1,2,total=8),shard(range(3,8),1,2),
                    shard(range(4,8),1,2),shard(range(4,9),1,2)[:-1]]:
            last.write_bytes(bad)
            self.verify(first,"invalid")

    def test_corrupt(self):
        path=self.root/"bad.gguf"
        payload=bytes(8192)
        high=2**64-1
        invalid=[
            b"", b"bad!"+document()[4:], b"GGUF"+u32(2)+document()[8:],
            b"GGUF"+u32(3)+u64(high)+u64(0), b"GGUF"+u32(3)+u64(0)+u64(high),
            document([meta("a",4,b"\0"*4)]*2),document([meta("a",7,b"\2")]),
            document([meta("a",9,array(8,high,b""))]),
            document([meta("a",9,array(11,high,b""))]),
            document([meta("a",8,u64(high))]), document([meta("a",99,b"\0")]),
            document([meta("general.alignment",4,u32(0))]),
            document([meta("general.alignment",4,u32(5))]),
            document(tensors=[descriptor("x",12,(16,16))],data=payload),
            document(tensors=[descriptor("x",0,())],data=payload),
            document(tensors=[descriptor("x",0,(1,1,1,1,1))],data=payload),
            document(tensors=[descriptor("x",0,(0,))],data=payload),
            document(tensors=[descriptor("x",0,(high,))],data=payload),
            document(tensors=[descriptor("x",0,(high,3))],data=payload),
            document(tensors=[descriptor("x",0,offset=1)],data=payload),
            document(tensors=[descriptor("x",0,offset=high-31)],data=payload),
            document(tensors=[descriptor("x",0),descriptor("y",0,offset=32)],data=payload),
            document(tensors=[descriptor("x",42)],data=payload),
            document(tensors=[descriptor("x",0)],data=b"\0"*6143),
        ]
        for i,b in enumerate(invalid):
            with self.subTest(case=i):
                path.write_bytes(b)
                self.verify(path,"invalid")

    @unittest.skipUnless(os.environ.get("GGUF_MODEL"),"optional local model")
    def test_local_model(self):
        self.verify(Path(os.environ["GGUF_MODEL"]).resolve(),"model")


if __name__=="__main__":
    unittest.main()
