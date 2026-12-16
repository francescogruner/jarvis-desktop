#pragma once

// Qwen4 byte-level BPE. The GGUF owns no storage used after construction.
// Compile as C++17 and link with -lpcre2-8.
#include "gguf.hpp"
#ifndef PCRE2_CODE_UNIT_WIDTH
#define PCRE2_CODE_UNIT_WIDTH 8
#endif
#include <pcre2.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <functional>
#include <limits>
#include <memory>
#include <queue>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

class Tokenizer {
    struct Rule { int rank, result; };
    using Pattern = std::unique_ptr<pcre2_code_8, decltype(&pcre2_code_free_8)>;
    using Match = std::unique_ptr<pcre2_match_data_8, decltype(&pcre2_match_data_free_8)>;

    // Qwen4 uses the Qwen3.5 Unicode segmentation, including combining marks,
    // ASCII contractions, one Unicode number at a time and trailing newlines.
    static Pattern pattern() {
        static constexpr char expr[] =
            R"re('(?:[sStTmMdD]|[rR][eE]|[vV][eE]|[lL][lL]))re"
            R"re(|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+|\p{N})re"
            R"re(| ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+)re";
        int error;
        PCRE2_SIZE offset;
        Pattern result(pcre2_compile_8(reinterpret_cast<PCRE2_SPTR8>(expr),
            PCRE2_ZERO_TERMINATED, PCRE2_UTF | PCRE2_UCP | PCRE2_ANCHORED,
            &error, &offset, nullptr), &pcre2_code_free_8);
        if (!result) throw std::runtime_error("Qwen4: PCRE2 Unicode unavailable");
        return result;
    }

    Pattern regex_ = pattern();
    std::vector<std::string> pieces_;
    std::vector<unsigned char> stop_;
    std::array<int, 256> single_{};
    std::array<std::vector<int>, 256> special_;
    std::unordered_map<std::string, int> normal_;
    std::unordered_map<std::uint64_t, Rule> rules_;

    // GPT byte alphabet: printable Latin-1 characters are literal. The other
    // 68 bytes are mapped, in byte order, onto U+0100 through U+0143.
    static std::string bytes(std::string_view encoded) {
        std::string result;
        result.reserve(encoded.size());
        for (std::size_t i = 0; i < encoded.size(); ++i) {
            unsigned c = static_cast<unsigned char>(encoded[i]);
            if (c >= 0xC2 && c <= 0xC5 && i + 1 < encoded.size()) {
                const unsigned lo = static_cast<unsigned char>(encoded[++i]);
                if ((lo & 0xC0) != 0x80) throw std::runtime_error("Qwen4: invalid BPE UTF-8");
                c = ((c & 31) << 6) | (lo & 63);
            } else if (c >= 128) {
                throw std::runtime_error("Qwen4: invalid BPE alphabet");
            }
            if (c >= 256 && c <= 288) c -= 256;
            else if (c >= 289 && c <= 322) c -= 162;
            else if (c == 323) c = 173;
            else if (c < 33 || (c > 126 && c < 161) || c == 173 || c > 255)
                throw std::runtime_error("Qwen4: invalid BPE byte");
            result.push_back(static_cast<char>(c));
        }
        return result;
    }

    static std::uint64_t key(int left, int right) {
        return (std::uint64_t(left) << 32) | std::uint32_t(right);
    }

    void word(std::string_view text, std::vector<int>& out) const {
        if (text.size() == 1) {
            out.push_back(single_[static_cast<unsigned char>(text.front())]);
            return;
        }
        // Qwen4 prefers a whole pre-token even if it has no merge rule.
        const auto whole = normal_.find(std::string(text));
        if (whole != normal_.end()) {
            out.push_back(whole->second);
            return;
        }

        // Each live node occupies the leftmost byte of its current span.
        // Ties between occurrences of a rule are resolved from left to right.
        struct Node { int id, prev, next; };
        using Event = std::pair<int, int>; // rank, original byte offset
        std::priority_queue<Event, std::vector<Event>, std::greater<Event>> pending;
        std::vector<Node> nodes;
        nodes.reserve(text.size());
        const int n = static_cast<int>(text.size());
        for (int i = 0; i < n; ++i) {
            const unsigned char b = static_cast<unsigned char>(text[i]);
            nodes.push_back({single_[b], i - 1, i + 1 == n ? -1 : i + 1});
        }
        const auto schedule = [&](int i) {
            if (i < 0 || nodes[i].next < 0) return;
            const auto rule = rules_.find(key(nodes[i].id, nodes[nodes[i].next].id));
            if (rule != rules_.end()) pending.emplace(rule->second.rank, i);
        };
        for (int i = 0; i + 1 < n; ++i) schedule(i);
        while (!pending.empty()) {
            const auto [rank, i] = pending.top();
            pending.pop();
            Node& left = nodes[i];
            if (left.id < 0 || left.next < 0) continue;
            Node& right = nodes[left.next];
            const auto rule = rules_.find(key(left.id, right.id));
            if (rule == rules_.end() || rule->second.rank != rank) continue; // stale
            left.id = rule->second.result;
            left.next = right.next;
            right.id = -1;
            if (left.next >= 0) nodes[left.next].prev = i;
            schedule(left.prev);
            schedule(i);
        }
        for (int i = 0; i >= 0; i = nodes[i].next) out.push_back(nodes[i].id);
    }

    void ordinary(std::string_view text, pcre2_match_data_8* match, std::vector<int>& out) const {
        std::size_t start = 0;
        while (start < text.size()) {
            // The first call validates the entire UTF-8 segment. Subsequent
            // offsets come only from Unicode matches on that same segment.
            const int rc = pcre2_match_8(regex_.get(),
                reinterpret_cast<PCRE2_SPTR8>(text.data()), text.size(), start,
                start ? PCRE2_NO_UTF_CHECK : 0, match, nullptr);
            if (rc < 1) throw std::invalid_argument("Qwen4: invalid UTF-8 or segmentation failure");
            const auto* bounds = pcre2_get_ovector_pointer_8(match);
            if (bounds[0] != start || bounds[1] <= start)
                throw std::runtime_error("Qwen4: incomplete segmentation");
            word(text.substr(start, bounds[1] - start), out);
            start = bounds[1];
        }
    }

public:
    explicit Tokenizer(const GGUF& file) {
        if (file.str("tokenizer.ggml.model") != "gpt2" || file.str("tokenizer.ggml.pre") != "qwen4")
            throw std::runtime_error("Expected a Qwen4 byte-level BPE tokenizer");
        pieces_ = file.strings("tokenizer.ggml.tokens");
        const auto types = file.ints("tokenizer.ggml.token_type");
        if (pieces_.empty() || pieces_.size() != types.size() ||
            pieces_.size() > std::size_t(std::numeric_limits<int>::max()))
            throw std::runtime_error("Qwen4: inconsistent vocabulary");
        stop_.assign(pieces_.size(), 0);
        single_.fill(-1);
        normal_.reserve(pieces_.size());
        for (int id = 0; id < static_cast<int>(pieces_.size()); ++id) {
            auto& token = pieces_[id];
            if (types[id] == 5) { token.clear(); continue; } // unused padding
            if (token.empty()) throw std::runtime_error("Qwen4: empty token");
            if (types[id] == 1) {
                token = bytes(token);
                if (!normal_.emplace(token, id).second)
                    throw std::runtime_error("Qwen4: duplicate vocabulary entry");
                if (token.size() == 1) single_[static_cast<unsigned char>(token[0])] = id;
            } else if (types[id] == 3 || types[id] == 4) {
                special_[static_cast<unsigned char>(token[0])].push_back(id);
                stop_[id] = token == "<|endoftext|>" || token == "<|im_end|>" ||
                            token == "<|fim_pad|>" || token == "<|repo_name|>" ||
                            token == "<|file_sep|>";
            } else {
                throw std::runtime_error("Qwen4: unsupported token type");
            }
        }
        for (int id : single_)
            if (id < 0) throw std::runtime_error("Qwen4: incomplete byte alphabet");
        for (auto& bucket : special_) {
            std::stable_sort(bucket.begin(), bucket.end(), [this](int a, int b) {
                return pieces_[a].size() > pieces_[b].size();
            });
        }
        for (const auto id : file.ints("tokenizer.ggml.eos_token_id")) {
            if (id < 0 || static_cast<std::size_t>(id) >= stop_.size())
                throw std::runtime_error("Qwen4: invalid EOS token");
            stop_[id] = 1;
        }
        const auto merges = file.strings("tokenizer.ggml.merges");
        if (merges.size() > std::size_t(std::numeric_limits<int>::max()))
            throw std::runtime_error("Qwen4: excessive merge table");
        rules_.reserve(merges.size());
        for (int rank = 0; rank < static_cast<int>(merges.size()); ++rank) {
            const std::string_view pair = merges[rank];
            const auto space = pair.find(' ');
            if (!space || space == pair.npos || space + 1 == pair.size())
                throw std::runtime_error("Qwen4: malformed merge");
            const auto a = bytes(pair.substr(0, space));
            const auto b = bytes(pair.substr(space + 1));
            const auto k = key(normal_.at(a), normal_.at(b));
            if (!rules_.emplace(k, Rule{rank, normal_.at(a + b)}).second)
                throw std::runtime_error("Qwen4: duplicate merge");
        }
    }

    std::vector<int> encode(const std::string& raw) const {
        if (raw.size() > std::size_t(std::numeric_limits<int>::max()))
            throw std::length_error("Qwen4: input too long");
        std::vector<int> out;
        Match match(pcre2_match_data_create_from_pattern_8(regex_.get(), nullptr),
                    &pcre2_match_data_free_8);
        if (!match) throw std::bad_alloc();
        std::size_t start = 0, pos = 0;
        while (pos < raw.size()) {
            const auto& bucket = special_[static_cast<unsigned char>(raw[pos])];
            const auto hit = std::find_if(bucket.begin(), bucket.end(), [&](int id) {
                const auto& token = pieces_[id];
                return raw.compare(pos, token.size(), token) == 0;
            });
            if (hit == bucket.end()) { ++pos; continue; }
            ordinary(std::string_view(raw).substr(start, pos - start), match.get(), out);
            out.push_back(*hit);
            pos += pieces_[*hit].size();
            start = pos;
        }
        ordinary(std::string_view(raw).substr(start), match.get(), out);
        return out;
    }

    // Individual pieces may end mid-codepoint. Concatenate bytes before UTF-8 decoding.
    std::string piece(int id) const { return pieces_.at(static_cast<std::size_t>(id)); }
    bool eos(int id) const {
        return id >= 0 && static_cast<std::size_t>(id) < stop_.size() && stop_[id] != 0;
    }
};
