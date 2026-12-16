// g++ -std=c++17 -O2 test_tokenizer.cpp -lpcre2-8 -o test_tokenizer
// ./test_tokenizer /path/to/first-shard.gguf
// Fixed expectations for the 248320-token Qwen4 35B vocabulary, independently
// checked in CPU-only vocabulary mode. No inference backend is required.
#include "tokenizer.hpp"
#include <iostream>

static void check(const Tokenizer& tok, const std::string& raw, const std::vector<int>& ids) {
    if (tok.encode(raw) != ids) throw std::runtime_error("encoding mismatch: " + raw);
    std::string decoded;
    for (int id : ids) decoded += tok.piece(id);
    if (decoded != raw) throw std::runtime_error("round trip failed: " + raw);
}

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: test_tokenizer first-shard.gguf\n";
        return 2;
    }
    try {
        // The metadata reader is intentionally destroyed before the tests.
        const Tokenizer tok{GGUF(argv[1])};
        check(tok, "", {});
        check(tok, "Ciao, com'è andata? 12345",
              {34, 21817, 11, 459, 6, 4311, 211999, 30, 220, 16, 17, 18, 19, 20});
        check(tok, " 😃 Grüße, café.\n你好世界!",
              {25677, 225, 196321, 11, 50203, 13, 198, 109266, 96748, 0});
        check(tok, "俱乐部", {104328}); // whole token without a merge rule
        check(tok, "È l’ora d'un caffè.\n  \té e\u0301\n",
              {168975, 324, 515, 6020, 293, 21372, 192488, 13, 198, 256, 197, 933, 378, 52033, 198});
        check(tok, "Hello, I'LL try...  42.07\r\n",
              {9419, 11, 353, 6, 3950, 1380, 1076, 220, 220, 19, 17, 13, 15, 22, 317});
        check(tok, std::string(" A\0B\1\t\n   \n \r\n", 14),
              {357, 188, 33, 189, 1517, 5690, 2449});
        check(tok, std::string(32, 'a') + "     \t  ",
              {67089, 67089, 67089, 67089, 406, 8424});
        check(tok, "<|im_start|>system\nRispondi brevemente in italiano.<|im_end|>\n"
                   "<|im_start|>user\nLa capitale d’Italia?<|im_end|>\n"
                   "<|im_start|>assistant\n<think>\n\n</think>\n\n",
              {248045, 8678, 198, 49, 158648, 5114, 7582, 68, 303, 57786, 13, 248046, 198,
               248045, 846, 198, 8482, 178048, 293, 515, 172767, 30, 248046, 198, 248045,
               74455, 198, 248068, 271, 248069, 271});
        check(tok, "<tool_call>{\"nome\":\"ciao\"}</tool_call>\n<|endoftext|>",
              {248058, 4754, 16578, 3147, 66, 21817, 8934, 248059, 198, 248044});
        for (int i = 248044; i < 248077; ++i) check(tok, tok.piece(i), {i});
        std::vector<int> stops;
        std::uint64_t digest = 14695981039346656037ull;
        for (int i = 0; i < 248320; ++i) {
            if (tok.eos(i)) stops.push_back(i);
            const auto part = tok.piece(i);
            for (unsigned char c : part) digest = (digest ^ c) * 1099511628211ull;
            digest = (digest ^ part.size()) * 1099511628211ull;
        }
        if (stops != std::vector<int>{248044, 248046, 248063, 248064, 248065})
            throw std::runtime_error("unexpected end-of-generation tokens");
        if (digest != 4014126828934852329ull)
            throw std::runtime_error("piece table changed");
        try {
            tok.encode(std::string("bad\xC3"));
            throw std::runtime_error("invalid UTF-8 accepted");
        } catch (const std::invalid_argument&) {}
        std::cout << "Qwen4 tokenizer OK: 248320 pieces, 33 control tokens, 5 EOG tokens\n";
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
