// DT5 of issue #341: the race countdown and the 1/60 s UI step follow measured time.
// Guest addresses are those of the debug ELF with TOC 0xE8A6C0.
#include "ppu_recomp.h"
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

void game_original_game_flow_update(ppu_context*);
void game_original_application_processing(ppu_context*);

namespace {
// MS_FRAME_TIME=0 selects the base arm of the A/B test: each wrapper calls only
// the original. An unset value or 1 enables the wrappers.
bool enabled() {
    static const bool value = [] {
        const char* mode = std::getenv("MS_FRAME_TIME");
        if (mode && std::strcmp(mode, "0") && std::strcmp(mode, "1"))
            throw std::runtime_error("MS_FRAME_TIME must be 0 or 1");
        return !mode || std::strcmp(mode, "0") != 0;
    }();
    return value;
}

// GAMEFLOWMANAGER fields (onMsgUpdate 0x390BD4). State 12 stores the frame
// counter +0x70 in +0x8C (0x391DD4). The readers 0x392EB4, 0x38FC5C and 0x38CAD0
// compute counter - start value. The wrapper sets that difference from the
// measured timer total, so each reader keeps its code.
constexpr std::uint32_t kState = 0x68u;
constexpr std::uint32_t kTimerTotal = 0x38u; // Timer + 0x08, measured microseconds.
constexpr std::uint32_t kFrameCounter = 0x70u;
constexpr std::uint32_t kCountdownStart = 0x8Cu;
constexpr std::uint64_t kCountdownSecsAddress = 0x10064124u; // GameFlow_CountDown321Secs
constexpr std::uint64_t kCountdownTicksAddress = 0x1013A634u; // GameFlow_Countdown321Ticks
constexpr std::uint32_t kStateLoad = 12u;
constexpr std::uint32_t kStateCountdown = 13u;

std::int64_t countdownStartUs = 0;
std::int64_t countdownFrames = 0;
std::chrono::steady_clock::time_point countdownStartHost{};
bool countdownActive = false;

// The 1/60 s words of evo::Ticker::update (0x3EB098), evo::GuiWidget::updateTime
// (0x57C9C8), evo::GuiBack::process (0x57C460), dlc::GuiWidget::updateTime
// (0x2CAA70) and dlc::GuiBack::process (0x2E46C8).
constexpr std::uint32_t kFrameTimeWords[] = {0xE8A248u, 0xE8D144u, 0xE8D13Cu,
                                             0xE88010u, 0xE88348u};
static_assert(sizeof(float) == sizeof(std::uint32_t), "float32 holds the guest step");
}

void motorstorm_countdown_time(ppu_context* context) {
    if (!enabled()) {
        game_original_game_flow_update(context);
        return;
    }
    const auto self = static_cast<std::uint32_t>(context->gpr[3]);
    const auto before = vm_read32(self + kState);
    game_original_game_flow_update(context);
    const auto after = vm_read32(self + kState);
    if (before == kStateLoad && after == kStateCountdown) {
        countdownStartUs = static_cast<std::int64_t>(vm_read64(self + kTimerTotal));
        countdownStartHost = std::chrono::steady_clock::now();
        countdownFrames = 0;
        countdownActive = true;
        std::fprintf(stderr, "[dt5] countdown start gfm=0x%08X ticks=%d\n", self,
                     static_cast<int>(vm_read32(kCountdownTicksAddress)));
    }
    if (!countdownActive) return;
    if (after != kStateCountdown) {
        countdownActive = false;
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - countdownStartHost).count();
        std::fprintf(stderr, "[dt5] countdown end frames=%lld us=%lld wall_ms=%lld\n",
                     static_cast<long long>(countdownFrames),
                     static_cast<long long>(static_cast<std::int64_t>(vm_read64(self + kTimerTotal)) - countdownStartUs),
                     static_cast<long long>(ms));
        return;
    }
    const auto ticks = static_cast<std::int64_t>(static_cast<std::int32_t>(vm_read32(kCountdownTicksAddress)));
    const auto secs = static_cast<std::int64_t>(static_cast<std::int32_t>(vm_read32(kCountdownSecsAddress)));
    const auto elapsed = static_cast<std::int64_t>(vm_read64(self + kTimerTotal)) - countdownStartUs;
    // The difference is 1 on the start frame, as in the guest code. It increases
    // by one for each 1/60 s of measured time: the digit is 3, never 4.
    const std::int64_t frames = 1 + elapsed * ticks / (secs * 1000000);
    vm_write32(self + kCountdownStart,
               vm_read32(self + kFrameCounter) - static_cast<std::uint32_t>(frames));
    ++countdownFrames;
}

void motorstorm_frame_time(ppu_context* context) {
    if (!enabled()) {
        game_original_application_processing(context);
        return;
    }
    // One step for each call of the frame function on this thread. The first call
    // of a thread has no earlier time and stores nothing. The host clock is used
    // because SetGamePause 0x38DD88 pauses the game timer T1.
    static thread_local std::chrono::steady_clock::time_point last{};
    static thread_local bool lastValid = false;
    const auto now = std::chrono::steady_clock::now();
    if (lastValid) {
        const float seconds = std::chrono::duration<float>(now - last).count();
        std::uint32_t bits = 0;
        std::memcpy(&bits, &seconds, sizeof(bits));
        for (const auto word : kFrameTimeWords) vm_write32(word, bits);
    }
    last = now;
    lastValid = true;
    game_original_application_processing(context);
}
