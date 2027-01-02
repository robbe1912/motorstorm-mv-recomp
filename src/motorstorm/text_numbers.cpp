// The game reads its text files number by number with the stream classes of its C++ library:
// evo::filesystem::text_ifstream::operator>>(float&) 0x631284 and operator>>(int&) 0x62DD68. A number takes about ten
// locks of the library, each one a system call, and at a race start this is most of a 3 s stretch of long frames.
// These wrappers read a number that lies in the buffer of the stream directly. MS_NATIVE_TEXT_NUMBERS: unset or 0 =
// original, 1 = direct, 2 = both, with a comparison of the value, the position and the state.
// Guest addresses are those of the debug ELF.
#include "ppu_recomp.h"
#include "text_numbers.h"
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_text_float(ppu_context*);
void game_original_text_int(ppu_context*);

namespace {
enum Mode { kOriginal, kDirect, kCompare };
struct State {
    Mode mode = kOriginal;
    std::atomic<std::uint64_t> direct{0}, original{0}, wrong{0};
    State() {
        const char* text = std::getenv("MS_NATIVE_TEXT_NUMBERS");
        if (text && (text[0] < '0' || text[0] > '2' || text[1]))
            throw std::runtime_error("MS_NATIVE_TEXT_NUMBERS must be 0, 1 or 2");
        mode = text ? static_cast<Mode>(text[0] - '0') : kOriginal;
        if (mode != kOriginal) std::fprintf(stderr, "[text-numbers] mode=%d\n", static_cast<int>(mode));
    }
    // A line at powers of two, because a run ends without an exit handler.
    void count(std::atomic<std::uint64_t>& counter) {
        const std::uint64_t n = counter.fetch_add(1, std::memory_order_relaxed) + 1;
        if (n >= 1024 && !(n & (n - 1)))
            std::fprintf(stderr, "[text-numbers] direct=%llu original=%llu wrong=%llu\n",
                static_cast<unsigned long long>(direct.load()), static_cast<unsigned long long>(original.load()),
                static_cast<unsigned long long>(wrong.load()));
    }
};
State& state() { static State value; return value; }

// The stream behind the reader object: its state, its flags and the free part of its buffer.
struct Stream {
    std::uint32_t ios = 0, next_at = 0, next = 0, end = 0;
    explicit Stream(std::uint32_t reader) {
        const std::uint32_t stream = vm_read32(reader) + 0x444;
        ios = stream + vm_read32(vm_read32(stream) - 12);
        const std::uint32_t buffer = vm_read32(ios + 0x28);
        if (!buffer) return;
        next_at = vm_read32(buffer + 0x20);
        next = vm_read32(next_at);
        if (next) end = vm_read32(vm_read32(buffer + 0x30));
    }
    // Good state, white space skipped, decimal, no tied stream.
    bool plain() const {
        return next && next < end && !vm_read32(ios + 8) && vm_read32(ios + 0x10) == 0x201 && !vm_read32(ios + 0x2C);
    }
    int byte(std::uint32_t i) const { return i < end - next ? vm_read8(next + i) : -1; }
};

template <class Value, class Read>
void run(ppu_context* context, void (*original)(ppu_context*), Read read) {
    State& current = state();
    if (current.mode == kOriginal) { original(context); return; }
    const std::uint32_t reader = static_cast<std::uint32_t>(context->gpr[3]), out = static_cast<std::uint32_t>(context->gpr[4]);
    const Stream stream(reader);
    Value value{};
    std::uint32_t taken = 0;
    const bool direct = stream.plain() && read([&](std::uint32_t i) { return stream.byte(i); }, value, taken);
    std::uint32_t bits;
    static_assert(sizeof value == sizeof bits);
    std::memcpy(&bits, &value, sizeof bits);
    if (!direct) { current.count(current.original); original(context); return; }
    if (current.mode == kCompare) {
        original(context);
        const Stream after(reader);
        if (vm_read32(out) != bits || after.next != stream.next + taken || vm_read32(after.ios + 8)) {
            if (current.wrong.fetch_add(1) < 16)
                std::fprintf(stderr, "[text-numbers] WRONG %s value %08X, original %08X; taken %u, original %d; state %u\n",
                    sizeof(Value) && original == game_original_text_float ? "float" : "int", bits, vm_read32(out), taken,
                    static_cast<int>(after.next - stream.next), vm_read32(after.ios + 8));
        }
    } else {
        vm_write32(out, bits);
        vm_write32(stream.next_at, stream.next + taken);
        // r3 keeps the reader object, which the original returns.
    }
    current.count(current.direct);
}
}  // namespace

void motorstorm_text_float(ppu_context* context) {
    run<float>(context, game_original_text_float, [](auto&& byte, float& value, std::uint32_t& taken) {
        return text_numbers::read_float(byte, value, taken);
    });
}

void motorstorm_text_int(ppu_context* context) {
    run<std::int32_t>(context, game_original_text_int, [](auto&& byte, std::int32_t& value, std::uint32_t& taken) {
        return text_numbers::read_int(byte, value, taken);
    });
}
