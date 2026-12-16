#pragma once

// Read-only GGUF v3 (little endian), no inference runtime required.
// The bytes in Tensor::data belong to the GGUF instance. Shape[0] is the
// contiguous dimension. Only descriptors and requested metadata are copied.
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#if defined(_WIN32)
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#else
#  include <fcntl.h>
#  include <sys/mman.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

struct Tensor {
    const std::uint8_t *data;
    std::vector<std::uint64_t> shape;
    std::uint32_t type;
    std::size_t bytes;
};

namespace gguf_detail {

[[noreturn]] inline void fail(const std::string &why) {
    throw std::runtime_error("GGUF: " + why);
}

inline std::size_t narrow(std::uint64_t n) {
    if (n > (std::numeric_limits<std::size_t>::max)()) fail("size conversion overflow");
    return static_cast<std::size_t>(n);
}

inline std::size_t product(std::size_t a, std::size_t b) {
    if (b && a > (std::numeric_limits<std::size_t>::max)() / b) fail("size overflow");
    return a * b;
}

class Mapping {
public:
    const std::uint8_t *data = nullptr;
    std::size_t size = 0;

    explicit Mapping(const std::string &path) {
        if (path.empty() || path.find('\0') != std::string::npos) fail("invalid path");
#ifdef _WIN32
        const int chars = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path.c_str(), -1, nullptr, 0);
        if (chars <= 0) fail("invalid UTF-8 path");
        std::wstring name(static_cast<std::size_t>(chars), L'\0');
        if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path.c_str(), -1, name.data(), chars))
            fail("cannot convert path");
        HANDLE file = CreateFileW(name.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) fail("cannot open " + path);
        LARGE_INTEGER length{};
        if (GetFileType(file) != FILE_TYPE_DISK || !GetFileSizeEx(file, &length) ||
            length.QuadPart < 24 || static_cast<std::uint64_t>(length.QuadPart) > SIZE_MAX) {
            CloseHandle(file);
            fail("invalid file size");
        }
        size = static_cast<std::size_t>(length.QuadPart);
        HANDLE map = CreateFileMappingW(file, nullptr, PAGE_READONLY, 0, 0, nullptr);
        CloseHandle(file);
        if (!map) fail("cannot map " + path);
        data = static_cast<const std::uint8_t *>(MapViewOfFile(map, FILE_MAP_READ, 0, 0, size));
        CloseHandle(map);
        if (!data) fail("cannot view " + path);
#else
        static_assert(sizeof(off_t) >= 8, "Compile with -D_FILE_OFFSET_BITS=64 for large GGUF files");
        const int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK);
        if (fd < 0) fail("cannot open " + path);
        struct stat st {};
        if (::fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 24 ||
            static_cast<std::uint64_t>(st.st_size) > SIZE_MAX) {
            ::close(fd);
            fail("invalid file size");
        }
        size = static_cast<std::size_t>(st.st_size);
        void *view = ::mmap(nullptr, size, PROT_READ, MAP_PRIVATE, fd, 0);
        ::close(fd);
        if (view == MAP_FAILED) fail("cannot map " + path);
        data = static_cast<const std::uint8_t *>(view);
#endif
    }

    Mapping(const Mapping &) = delete;
    Mapping &operator=(const Mapping &) = delete;

    ~Mapping() {
#ifdef _WIN32
        UnmapViewOfFile(data);
#else
        ::munmap(const_cast<std::uint8_t *>(data), size);
#endif
    }
};

struct Reader {
    const std::uint8_t *p;
    std::size_t left;

    const std::uint8_t *take(std::size_t n) {
        if (n > left) fail("truncated section");
        const auto *old = p;
        p += n;
        left -= n;
        return old;
    }

    template<class T> T get() {
        T out;
        std::memcpy(&out, take(sizeof(T)), sizeof(T));
        return out;
    }

    std::size_t count() { return narrow(get<std::uint64_t>()); }

    std::string string() {
        const auto n = count();
        return std::string(reinterpret_cast<const char *>(take(n)), n);
    }

    std::string name(std::size_t maxlen) {
        const auto n = count();
        if (n == 0 || n > maxlen) fail("invalid name length");
        const auto *raw = take(n);
        if (std::memchr(raw, 0, n)) fail("NUL in name");
        return std::string(reinterpret_cast<const char *>(raw), n);
    }
};

// GGUF metadata type IDs, separate from tensor encoding IDs.
enum ValueType : std::uint32_t {
    U8=0, I8=1, U16=2, I16=3, U32=4, I32=5, F32=6,
    Boolean=7, String=8, Array=9, U64=10, I64=11, F64=12
};

inline std::size_t width(std::uint32_t type) {
    switch (type) {
        case U8: case I8: case Boolean: return 1;
        case U16: case I16: return 2;
        case U32: case I32: case F32: return 4;
        case U64: case I64: case F64: return 8;
        case String: case Array: return 0;
        default: fail("invalid metadata type");
    }
}

// Bound nesting and materialized arrays. Token strings are byte strings and
// may contain NULs or incomplete UTF-8. Never interpret them as C strings.
inline void skip(Reader &r, std::uint32_t type, std::size_t n, unsigned depth=0) {
    if (depth > 32) fail("metadata nesting limit");
    const auto fixed = width(type);
    if (fixed) {
        const auto *raw = r.take(product(n, fixed));
        if (type == Boolean && std::any_of(raw, raw + n, [](std::uint8_t v){ return v > 1; }))
            fail("invalid boolean");
        return;
    }
    if (n > r.left / (type == String ? 8 : 12)) fail("invalid metadata count");
    for (std::size_t i = 0; i < n; ++i) {
        if (type == String) {
            r.take(r.count());
        } else {
            const auto inner = r.get<std::uint32_t>();
            const auto length = r.count();
            skip(r, inner, length, depth + 1);
        }
    }
}

inline std::int64_t integer(Reader &r, std::uint32_t type) {
    switch (type) {
        case Boolean: case U8: return r.get<std::uint8_t>();
        case I8: return r.get<std::int8_t>();
        case U16: return r.get<std::uint16_t>();
        case I16: return r.get<std::int16_t>();
        case U32: return r.get<std::uint32_t>();
        case I32: return r.get<std::int32_t>();
        case U64: {
            const auto x = r.get<std::uint64_t>();
            if (x > INT64_MAX) fail("unsigned metadata exceeds int64");
            return static_cast<std::int64_t>(x);
        }
        case I64: return r.get<std::int64_t>();
        default: fail("expected integer or boolean metadata");
    }
}

struct Value { std::uint32_t type; Reader payload; };
using Metadata = std::unordered_map<std::string, Value>;

inline Metadata metadata(Reader &r, std::size_t count) {
    if (count > r.left / 14 || count > 1000000) fail("invalid metadata key count");
    Metadata result;
    for (std::size_t i=0; i<count; ++i) {
        const auto key = r.name(65535);
        const auto type = r.get<std::uint32_t>();
        const Reader start = r;
        skip(r, type, 1);
        const Value value{type, {start.p, start.left-r.left}};
        if (!result.emplace(key,value).second) fail("duplicate metadata key: " + key);
    }
    return result;
}

inline std::size_t number(const Metadata &m, const char *key, std::size_t fallback) {
    auto it = m.find(key);
    if (it == m.end()) return fallback;
    auto value = it->second;
    if (value.type == Boolean) fail("expected numeric field " + std::string(key));
    auto x = integer(value.payload, value.type);
    if (x < 0) fail("negative field " + std::string(key));
    return narrow(static_cast<std::uint64_t>(x));
}

struct Encoding { std::size_t elements, bytes; };
inline Encoding encoding(std::uint32_t type) {
    switch (type) {
        case 0:  return {1,4};     // F32
        case 1:  return {1,2};     // F16
        case 30: return {1,2};     // BF16
        case 8:  return {32,34};   // Q8_0
        case 12: return {256,144}; // Q4_K
        case 13: return {256,176}; // Q5_K
        case 14: return {256,210}; // Q6_K
        case 20: return {32,18};   // IQ4_NL
        case 23: return {256,136}; // IQ4_XS
        default: fail("unsupported tensor type " + std::to_string(type));
    }
}

using Index = std::unordered_map<std::string, Tensor>;

inline void tensors(Reader &r, std::size_t file_size, std::size_t count,
                    std::size_t alignment, Index &index) {
    if (alignment == 0 || alignment % 8 != 0) fail("invalid alignment");
    if (count > r.left / 33 || count > 1000000 - index.size()) fail("invalid tensor count");
    if (!count) return;
    struct Record { std::size_t offset; Tensor *tensor; };
    std::vector<Record> entries;
    for (std::size_t i=0; i<count; ++i) {
        const auto name = r.name(64);
        const auto rank = r.get<std::uint32_t>();
        if (rank == 0 || rank > 4) fail("invalid rank: " + name);
        Tensor t{};
        std::size_t elements = 1;
        for (std::uint32_t j=0; j<rank; ++j) {
            const auto length = r.count();
            if (length == 0) fail("empty dimension: " + name);
            elements = product(elements,length);
            t.shape.push_back(length);
        }
        t.type = r.get<std::uint32_t>();
        const auto block = encoding(t.type);
        if (t.shape[0] % block.elements != 0) fail("partial quantization block: " + name);
        t.bytes = product(elements / block.elements,block.bytes);
        const auto offset = r.count();
        if (offset % alignment) fail("misaligned tensor: " + name);
        const auto inserted = index.emplace(name,std::move(t));
        if (!inserted.second) fail("duplicate tensor: " + name);
        // unordered_map rehash does not invalidate pointers to elements.
        entries.push_back({offset, &inserted.first->second});
    }
    const auto tail = (file_size - r.left) % alignment;
    if (tail) r.take(alignment - tail);
    std::sort(entries.begin(),entries.end(),[](const Record &a, const Record &b){return a.offset < b.offset;});
    std::size_t end = 0;
    for (const auto &rec : entries) {
        if (rec.offset < end) fail("overlapping tensors");
        if (rec.offset > r.left || rec.tensor->bytes > r.left - rec.offset) fail("tensor exceeds data region");
        rec.tensor->data = r.p + rec.offset;
        end = rec.offset + rec.tensor->bytes;
    }
}

inline std::string digits(std::size_t x) {
    auto s = std::to_string(x);
    if (s.size()>5) fail("invalid shard number");
    return std::string(5-s.size(),'0') + s;
}

inline std::string shard(const std::string &first, std::size_t index, std::size_t total) {
    const auto suffix = "-of-" + digits(total) + ".gguf";
    const auto tail = "-00001" + suffix;
    if (first.size() < tail.size() || first.compare(first.size()-tail.size(),tail.size(),tail) != 0)
        fail("expected first shard ending in " + tail);
    return first.substr(0, first.size()-tail.size()) + "-" + digits(index+1) + suffix;
}

} // namespace gguf_detail

class GGUF {
    std::vector<std::unique_ptr<gguf_detail::Mapping>> files_;
    gguf_detail::Metadata meta_;
    gguf_detail::Index tensors_;

    gguf_detail::Value value(const std::string &key) const {
        auto it=meta_.find(key);
        if (it==meta_.end()) gguf_detail::fail("missing metadata: " + key);
        return it->second;
    }

public:
    explicit GGUF(const std::string &first) {
        using namespace gguf_detail;
        const std::uint16_t endian=1;
        if (*reinterpret_cast<const unsigned char *>(&endian) != 1) fail("requires little-endian host");
        std::size_t parts=1, total=0;
        for (std::size_t idx=0; idx<parts; ++idx) {
            const auto path = idx ? shard(first,idx,parts) : first;
            auto file=std::make_unique<Mapping>(path);
            Reader r{file->data,file->size};
            if (std::memcmp(r.take(4),"GGUF",4) != 0 || r.get<std::uint32_t>() != 3)
                fail("expected little-endian GGUF v3");
            const auto count = r.count();
            const auto keys = r.count();
            auto m=metadata(r,keys);
            const auto declared=number(m,"split.count",1);
            if (!idx) parts=declared;
            if (parts==0 || parts>99999 || declared!=parts ||
                number(m,"split.no",parts>1 ? SIZE_MAX : 0)!=idx)
                fail("inconsistent shard index or count");
            if (m.count("split.tensors.count")) {
                auto n=number(m,"split.tensors.count",0);
                if (!n || n>1000000 || (total && total!=n)) fail("inconsistent split tensor count");
                total=n;
            }
            if (idx) {
                for (auto key : {"general.architecture","general.name"}) {
                    if (!meta_.count(key) || !m.count(key)) continue;
                    auto a=meta_.at(key), b=m.at(key);
                    if (a.type!=String || b.type!=String || a.payload.left!=b.payload.left ||
                        std::memcmp(a.payload.p,b.payload.p,a.payload.left)!=0) fail("different model in shard");
                }
            }
            tensors(r,file->size,count,number(m,"general.alignment",32),tensors_);
            if (!idx) meta_=std::move(m);
            files_.push_back(std::move(file));
        }
        if (total && total!=tensors_.size()) fail("split tensor total mismatch");
    }

    bool has(const std::string &name) const { return tensors_.count(name)!=0; }
    bool has_key(const std::string &key) const { return meta_.count(key)!=0; }

    const Tensor &at(const std::string &name) const {
        auto it=tensors_.find(name);
        if (it==tensors_.end()) gguf_detail::fail("missing tensor: " + name);
        return it->second;
    }

    std::string str(const std::string &key) const {
        auto v=value(key);
        if (v.type!=gguf_detail::String) gguf_detail::fail("expected string: " + key);
        return v.payload.string();
    }

    std::vector<std::string> strings(const std::string &key) const {
        auto v=value(key);
        if (v.type!=gguf_detail::Array || v.payload.get<std::uint32_t>()!=gguf_detail::String)
            gguf_detail::fail("expected string array: " + key);
        const auto n=v.payload.count();
        if (n > (1u<<24)) gguf_detail::fail("string array too large");
        std::vector<std::string> result;
        result.reserve(n);
        for (std::size_t i=0; i<n; ++i) result.push_back(v.payload.string());
        return result;
    }

    std::vector<std::int64_t> ints(const std::string &key) const {
        auto v=value(key);
        auto type=v.type;
        std::size_t n=1;
        if (type==gguf_detail::Array) {
            type=v.payload.get<std::uint32_t>();
            n=v.payload.count();
        }
        if (type==gguf_detail::Array || type==gguf_detail::String ||
            type==gguf_detail::F32 || type==gguf_detail::F64)
            gguf_detail::fail("expected integer metadata: " + key);
        if (n > (1u<<24)) gguf_detail::fail("integer array too large");
        std::vector<std::int64_t> result;
        result.reserve(n);
        for (std::size_t i=0; i<n; ++i) result.push_back(gguf_detail::integer(v.payload,type));
        return result;
    }
};
