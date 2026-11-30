/* Adapter of the native compressor block leaf: runtime mode, fallback log, registration.
 * MS_NATIVE_COMPRESSOR_BLOCK selects the mode once, at the first preparation:
 *   reference (unset, 0)  the leaf declines; the interpreter runs the function
 *   shadow                the leaf compares the kernel with the interpreter, then the
 *                         interpreter runs the real context
 *   native (1)            the kernel runs the function
 * The build option PORT_NATIVE_COMPRESSOR_BLOCK adds this unit. See docs/NATIVE_GAME.md. */
#include "compressor_block_leaf.h"
#include "spu_native_leaf.h"
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <stdexcept>

namespace {
enum class Mode { reference, shadow, native };
struct State {
    Mode mode = Mode::reference;
    std::atomic<std::uint64_t> fallbacks{0};
    State() {
        const char* text = std::getenv("MS_NATIVE_COMPRESSOR_BLOCK");
        if (!text || !std::strcmp(text, "0") || !std::strcmp(text, "reference")) {}
        else if (!std::strcmp(text, "shadow")) mode = Mode::shadow;
        else if (!std::strcmp(text, "1") || !std::strcmp(text, "native")) mode = Mode::native;
        else throw std::invalid_argument("Invalid MS_NATIVE_COMPRESSOR_BLOCK mode");
        std::fprintf(stderr, "[native-compressor-block] mode=%s\n", text ? text : "reference");
    }
};
State& state() { static State value; return value; }
[[noreturn]] void error(const char* reason) {
    std::fprintf(stderr, "NATIVE_COMPRESSOR_BLOCK_ERROR %s\n", reason); std::abort();
}
int leaf_mode(Mode mode) {
    if (mode == Mode::shadow) return COMPRESSOR_BLOCK_SHADOW;
    if (mode == Mode::native) return COMPRESSOR_BLOCK_NATIVE;
    return COMPRESSOR_BLOCK_REFERENCE;
}
int prepare(const spu_context* ctx, std::uint64_t remaining, spu_native_leaf_plan* plan) try {
    State& current = state();
    const char* decline = nullptr;
    const int accepted = compressor_block_prepare(ctx, remaining, plan, leaf_mode(current.mode), &decline);
    if (!accepted && decline && std::strcmp(decline, "mode")) {
        const auto count = current.fallbacks.fetch_add(1, std::memory_order_relaxed) + 1;
        if (count == 1 || count % 1024 == 0)
            std::fprintf(stderr, "[native-compressor-block] INTERPRETER fallback=%llu reason=%s\n",
                static_cast<unsigned long long>(count), decline);
    }
    return accepted;
} catch (const std::exception& failure) { error(failure.what()); }
catch (...) { error("unknown preparation exception"); }
struct Register {
    Register() {
        const spu_native_leaf descriptor{COMPRESSOR_BLOCK_BEGIN_PC, COMPRESSOR_BLOCK_END_PC, prepare};
        if (spu_native_leaf_register(&descriptor)) error("leaf registration failed");
    }
} registration;
} // namespace
