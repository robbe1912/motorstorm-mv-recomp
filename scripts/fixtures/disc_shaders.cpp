// Fixture of scripts/check_disc_shaders.py: src/motorstorm/disc_shaders.cpp on an authored packed file. No game data.
//   disc_shaders.exe <folder with PS3_GAME, or -> <cache folder, or -> [the blocks, unpacked by this program]
// Prints each program that it hands over ("program <fnv> <size> <ahead>") and waits until the scan is over.
#include "disc_shaders.h"
#include "evo_pack.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#endif

static thread_local int ahead;
static std::string cache;
static std::mutex mutex_;
static std::vector<std::string> lines;
static std::atomic<bool> hold{false};   // "hold": the first program takes a while, and the other threads overtake
extern "C" {
const char* ppu_vfs_root = nullptr;
}
// Reads of files that this process asked the system for, or -1.
static long long reads() {
#ifdef _WIN32
    IO_COUNTERS counters;
    return GetProcessIoCounters(GetCurrentProcess(), &counters) ? static_cast<long long>(counters.ReadOperationCount) : -1;
#else
    std::ifstream io("/proc/self/io");
    for (std::string line; std::getline(io, line);)
        if (line.rfind("syscr: ", 0) == 0) return std::stoll(line.substr(7));
    return -1;
#endif
}
extern "C" int rsx_shader_prepare_ahead(int on) { const int before = ahead; ahead = on; return before; }
extern "C" int rsx_shader_prepare_directory(wchar_t* out, unsigned capacity) {
    if (cache.empty() || cache.size() >= capacity) return 0;
    std::copy(cache.begin(), cache.end(), out);
    out[cache.size()] = 0;
    return 1;
}
void motorstorm_prepare_program(const std::uint8_t* blob, std::uint32_t size) {
    if (hold.exchange(false)) std::this_thread::sleep_for(std::chrono::milliseconds(200));
    unsigned long long h = 14695981039346656037ull;
    for (std::uint32_t i = 0; i < size; ++i) h = (h ^ blob[i]) * 1099511628211ull;
    char line[80];
    std::snprintf(line, sizeof line, "program %016llx %u %d", h, size, ahead);
    const std::lock_guard<std::mutex> lock(mutex_);
    lines.push_back(line);
}
static std::vector<std::uint8_t> file(const char* path) {
    std::ifstream in(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
}

int main(int argc, char** argv) {
    if (argc == 3 && !std::strcmp(argv[1], "unpack")) {   // each block of a file: its unpacked bytes, or "bad"
        const std::vector<std::uint8_t> blocks = file(argv[2]);
        std::vector<std::uint8_t> out(0x8000 + 64);
        for (std::size_t at = 0; at + 4 <= blocks.size();) {
            const std::size_t size = evo_pack::be32(&blocks[at]);
            at += 4;
            std::fill(out.begin(), out.end(), std::uint8_t(0xA5));
            const std::vector<std::uint8_t> block(blocks.begin() + std::ptrdiff_t(at), blocks.begin() + std::ptrdiff_t(at + size));   // its own memory
            const std::size_t got = evo_pack::unpack(block.data(), size, out.data(), 0x8000);
            for (int i = 0; i < 64; ++i)
                if (out[0x8000 + std::size_t(i)] != 0xA5) { std::puts("wrote past the room"); return 1; }
            if (!got) std::puts("bad");
            else {
                unsigned long long h = 14695981039346656037ull;
                for (std::size_t i = 0; i < got; ++i) h = (h ^ out[i]) * 1099511628211ull;
                std::printf("%zu %016llx\n", got, h);
            }
            at += size;
        }
        return 0;
    }
    if (argc != 4) return 2;
    if (std::strcmp(argv[1], "-")) ppu_vfs_root = argv[1];
    if (std::strcmp(argv[2], "-")) cache = argv[2];
    hold = !std::strcmp(argv[3], "hold");
    const long long before = reads();
    motorstorm_disc_shaders_start();
    motorstorm_disc_shaders_start();
    // The scan ends with a line on stderr, which goes to a file. "short": there should be none.
    const int rounds = !std::strcmp(argv[3], "short") ? 60 : 6000;
    const char* const log = std::getenv("DISC_SHADERS_LOG");
    std::error_code error;
    for (int i = 0; i < rounds && !std::filesystem::file_size(log, error); ++i) std::this_thread::sleep_for(std::chrono::milliseconds(5));
    std::printf("reads %lld\n", before < 0 ? -1 : reads() - before);
    const std::lock_guard<std::mutex> lock(mutex_);
    for (const std::string& line : lines) std::puts(line.c_str());
    return ahead;
}
