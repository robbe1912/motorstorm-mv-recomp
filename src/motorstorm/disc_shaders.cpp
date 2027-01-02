// MS_DISC_SHADERS=1: the shaders of the whole disc are compiled ahead of time.
//
// RSX_SHADER_PREPARE=1 compiles the shaders of a track while the game loads it. This module gives the same background
// compiler all others too, once the game has read its first shader. They wait behind those that the game loads.
//
// The game keeps its files in one packed file: cache_ps3.dat holds blocks of 32 KB (evo_pack.h), cache_ps3.cnk the
// number of blocks and the packed size of each. The first start unpacks all of them on threads of low priority and finds
// the programs by the mark of their format (shader_blob.h). Their places go to the file "disc-shaders.txt" beside the
// compiled shaders, so a later start only reads these blocks. The compiled shaders are in the disk cache by then, and a
// changed translator or compiler finds the programs that it needs here.
#include "disc_shaders.h"
#include "evo_pack.h"
#include "shader_blob.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#endif

extern "C" const char* ppu_vfs_root;   // the disc folder, or the PS3_GAME folder itself (the launcher config)
extern "C" int rsx_shader_prepare_ahead(int on);
extern "C" int rsx_shader_prepare_directory(wchar_t* out, unsigned capacity);

namespace {
constexpr std::uint32_t kBlock = 0x8000;    // unpacked bytes of a block
constexpr std::uint32_t kRun = 64;          // blocks that a thread takes at once
constexpr std::uint32_t kMost = kBlock;     // no program is larger, so one block more than a run is enough
constexpr const char* kVersion = "disc-shaders 1";

struct Place { std::uint64_t at; std::uint32_t size; };

std::uint64_t hash(const std::uint8_t* bytes, std::size_t size) {   // FNV-1a
    std::uint64_t h = 14695981039346656037ull;
    for (std::size_t i = 0; i < size; ++i) h = (h ^ bytes[i]) * 1099511628211ull;
    return h;
}

// Behind the game for the processor and for the disk: it loads its menus at the same time.
void low_priority() {
#ifdef _WIN32
    SetThreadPriority(GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN);
#endif
}

// The data file without a buffer: each read is one read of the disk. A std::ifstream of Windows asks for 4 KB at a time.
class DataFile {
public:
    explicit DataFile(const std::filesystem::path& path) {
#ifdef _WIN32
        file_ = _wfopen(path.c_str(), L"rb");
#else
        file_ = std::fopen(path.c_str(), "rb");
#endif
        if (file_) std::setvbuf(file_, nullptr, _IONBF, 0);
    }
    ~DataFile() {
        if (file_) std::fclose(file_);
    }
    DataFile(const DataFile&) = delete;
    DataFile& operator=(const DataFile&) = delete;
    bool read(std::uint64_t at, std::uint8_t* out, std::size_t size) {
        if (!file_) return false;
#ifdef _WIN32
        if (_fseeki64(file_, static_cast<long long>(at), SEEK_SET)) return false;
#else
        if (fseeko(file_, static_cast<off_t>(at), SEEK_SET)) return false;
#endif
        return std::fread(out, 1, size, file_) == size;
    }

private:
    std::FILE* file_ = nullptr;
};

class Pack {
public:
    bool open(const std::filesystem::path& folder) {
        std::ifstream table(folder / "cache_ps3.cnk", std::ios::binary);
        std::vector<char> text((std::istreambuf_iterator<char>(table)), std::istreambuf_iterator<char>());
        const auto* const bytes = reinterpret_cast<const std::uint8_t*>(text.data());
        if (text.size() < 8 || (text.size() & 3)) return false;
        const std::uint32_t blocks = evo_pack::be32(bytes);
        if (!blocks || blocks != text.size() / 4 - 1) return false;
        at_.resize(std::size_t(blocks) + 1);
        for (std::uint32_t i = 0; i < blocks; ++i) at_[i + 1] = at_[i] + evo_pack::be32(bytes + 4 + 4 * std::size_t(i));
        path_ = folder / "cache_ps3.dat";
        std::error_code error;
        if (std::filesystem::file_size(path_, error) != at_.back() || error) return false;
        identity_ = hash(bytes, text.size());
        return true;
    }
    std::uint32_t blocks() const { return static_cast<std::uint32_t>(at_.size() - 1); }
    // Of the disc: the table with the packed size of each block. The size of the data file must fit to it. Other data with
    // the same sizes is not seen here: a program that is not at its place ends the use of a list, a new one is not found.
    std::uint64_t identity() const { return identity_; }
    const std::filesystem::path& path() const { return path_; }

    // Unpacks `count` blocks to `out`. A damaged block is zeros, and counts. False when the file cannot be read.
    bool unpack(DataFile& file, std::uint32_t first, std::uint32_t count, std::vector<std::uint8_t>& packed, std::vector<std::uint8_t>& out,
                std::uint32_t& damaged) const {
        const std::uint64_t begin = at_[first], size = at_[first + count] - begin;
        packed.resize(static_cast<std::size_t>(size));
        out.assign(std::size_t(count) * kBlock, 0);
        if (!file.read(begin, packed.data(), packed.size())) return false;
        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint64_t from = at_[first + i] - begin, to = at_[first + i + 1] - begin;
            std::uint8_t* const block = out.data() + std::size_t(i) * kBlock;
            if (!evo_pack::unpack(packed.data() + from, static_cast<std::size_t>(to - from), block, kBlock)) {
                std::memset(block, 0, kBlock);
                ++damaged;
            }
        }
        return true;
    }

private:
    std::vector<std::uint64_t> at_;
    std::filesystem::path path_;
    std::uint64_t identity_ = 0;
};

// Every program of the disc once: hands it over, and gives its place.
class Scan {
public:
    explicit Scan(const Pack& pack) : pack_(pack) {}
    bool whole() const { return !damaged_; }   // each block was read: only then the places are a list for later starts
    std::vector<Place> run() {
        const unsigned threads = std::clamp(std::thread::hardware_concurrency() / 2, 1u, 8u);
        std::vector<std::thread> others;
        for (unsigned i = 1; i < threads; ++i) others.emplace_back([this] { low_priority(); work(); });
        work();
        for (std::thread& other : others) other.join();
        std::sort(places_.begin(), places_.end(), [](const Place& a, const Place& b) { return a.at < b.at; });
        return failed_ ? std::vector<Place>() : places_;
    }

private:
    void work() {
        rsx_shader_prepare_ahead(1);
        DataFile file(pack_.path());
        std::vector<std::uint8_t> packed, out;
        std::uint32_t damaged = 0;
        for (std::uint32_t first; !failed_ && (first = next_.fetch_add(kRun)) < pack_.blocks();) {
            const std::uint32_t own = std::min(kRun, pack_.blocks() - first), count = std::min(own + 1, pack_.blocks() - first);
            if (!pack_.unpack(file, first, count, packed, out, damaged)) { failed_ = true; break; }
            find(out, std::size_t(own) * kBlock, std::uint64_t(first) * kBlock);
        }
        if (damaged) damaged_ = true;
        rsx_shader_prepare_ahead(0);
    }
    void find(const std::vector<std::uint8_t>& bytes, std::size_t own, std::uint64_t base) {
        const std::uint8_t *const begin = bytes.data(), *const end = begin + bytes.size();
        for (const std::uint8_t* p = begin; (p = shader_blob::next(p, begin + own, end)) != nullptr; ++p) {
            const std::uint32_t size = shader_blob::size(p, static_cast<std::size_t>(end - p));
            if (!size || size > kMost) continue;
            {
                const std::uint64_t at = base + static_cast<std::uint64_t>(p - begin);
                const std::lock_guard<std::mutex> lock(mutex_);
                const auto [entry, fresh] = known_.try_emplace(hash(p, size), places_.size());
                if (!fresh) {                              // the list has its first place, whichever thread was faster
                    places_[entry->second].at = std::min(places_[entry->second].at, at);
                    continue;
                }
                places_.push_back({at, size});
            }
            motorstorm_prepare_program(p, size);
        }
    }

    const Pack& pack_;
    std::atomic<std::uint32_t> next_{0};
    std::atomic<bool> failed_{false}, damaged_{false};
    std::mutex mutex_;
    std::unordered_map<std::uint64_t, std::size_t> known_;   // of the bytes of a program: its number in places_
    std::vector<Place> places_;
};

// The list of an earlier start. Empty when there is none, or one of another disc, or a torn one.
std::vector<Place> read_list(const std::filesystem::path& path, const Pack& pack) {
    std::ifstream file(path);
    std::string version, line;
    std::getline(file, version);
    std::getline(file, line);
    unsigned long long identity = 0, count = 0;
    if (version != kVersion || std::sscanf(line.c_str(), "%llx %llu", &identity, &count) != 2 || identity != pack.identity() || !count || count > 65536) return {};
    std::vector<Place> places;
    const std::uint64_t end = std::uint64_t(pack.blocks()) * kBlock;
    while (places.size() < count && std::getline(file, line)) {
        unsigned long long at = 0;
        unsigned size = 0;
        if (std::sscanf(line.c_str(), "%llx %x", &at, &size) != 2 || !size || size > kMost || at >= end || size > end - at) return {};
        places.push_back({at, size});
    }
    return places.size() == count && std::getline(file, line) && line == "end" ? places : std::vector<Place>();
}
void write_list(const std::filesystem::path& path, const Pack& pack, const std::vector<Place>& places) {
    std::filesystem::path fresh = path;
    fresh += ".new";
    std::error_code error;
    std::filesystem::create_directories(path.parent_path(), error);
    {
        std::ofstream file(fresh, std::ios::trunc);
        char line[64];
        std::snprintf(line, sizeof line, "%s\n%016llx %zu\n", kVersion, static_cast<unsigned long long>(pack.identity()), places.size());
        file << line;
        for (const Place& place : places) {
            std::snprintf(line, sizeof line, "%llx %x\n", static_cast<unsigned long long>(place.at), place.size);
            file << line;
        }
        file << "end\n";
        if (!file.flush()) error = std::make_error_code(std::errc::io_error);
    }
    if (!error) std::filesystem::rename(fresh, path, error);
    if (error) std::filesystem::remove(fresh, error);
}
// Hands over the programs of the list. False when one is not at its place.
bool prepare_list(const Pack& pack, const std::vector<Place>& places) {
    DataFile file(pack.path());
    std::vector<std::uint8_t> packed, out;
    std::uint32_t first = 0, count = 0, damaged = 0;       // blocks in `out`; zeros have no program, so a damaged one ends this
    for (const Place& place : places) {
        const auto from = static_cast<std::uint32_t>(place.at / kBlock), to = static_cast<std::uint32_t>((place.at + place.size - 1) / kBlock);
        if (!count || from < first || to >= first + count) {
            first = from;
            count = to - from + 1;
            if (!pack.unpack(file, first, count, packed, out, damaged)) return false;
        }
        const std::uint8_t* const p = out.data() + (place.at - std::uint64_t(first) * kBlock);
        if (shader_blob::size(p, place.size) != place.size) return false;
        motorstorm_prepare_program(p, place.size);
    }
    return true;
}

// The folder of the packed file. The root is the disc folder (<root>/PS3_GAME/USRDIR) or, with the launcher
// config, the PS3_GAME folder itself (<root>/USRDIR); the file system of the runtime accepts both shapes.
std::filesystem::path packed_folder(const std::filesystem::path& root) {
    const std::filesystem::path disc = root / "PS3_GAME" / "USRDIR", flat = root / "USRDIR";
    std::error_code error;
    if (!std::filesystem::exists(disc / "cache_ps3.cnk", error) && std::filesystem::exists(flat / "cache_ps3.cnk", error)) return flat;
    return disc;
}

void work(const std::filesystem::path& folder, const std::filesystem::path& list) {
    low_priority();
    const auto start = std::chrono::steady_clock::now();
    Pack pack;
    if (!pack.open(folder)) {
        std::fprintf(stderr, "[DISCSHADERS] no packed file of this format: %s\n", folder.string().c_str());
        return;
    }
    rsx_shader_prepare_ahead(1);
    std::vector<Place> places = read_list(list, pack);
    const bool known = !places.empty() && prepare_list(pack, places);
    rsx_shader_prepare_ahead(0);
    if (!known) {
        Scan scan(pack);
        places = scan.run();
        if (!places.empty() && scan.whole()) write_list(list, pack, places);
    }
    const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    std::fprintf(stderr, "[DISCSHADERS] %zu programs, %s, %.2f s\n", places.size(), known ? "from the list" : "from all blocks of the disc", seconds);
}
}  // namespace

void motorstorm_disc_shaders_start() {
    static std::once_flag once;
    std::call_once(once, [] {
        const char* const mode = std::getenv("MS_DISC_SHADERS");
        if (!mode || std::strcmp(mode, "1")) return;
        wchar_t cache[1024];
        if (!ppu_vfs_root || !rsx_shader_prepare_directory(cache, 1024)) {
            std::fprintf(stderr, "[DISCSHADERS] off: it needs RSX_SHADER_PREPARE=1 and the disk cache of the shaders\n");
            return;
        }
        const std::filesystem::path folder = packed_folder(std::filesystem::u8path(ppu_vfs_root));
        std::thread(work, folder, std::filesystem::path(cache) / "disc-shaders.txt").detach();
    });
}
