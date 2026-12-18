// MS_LOAD_HOLD_TICKS (issue 333, harness round 6): the end of
// GAME_MODE_INTRO waits for the plan tick.
//
// GAMEFLOWMANAGER::onMsgUpdate (0x00390BD4) runs one step of the game flow
// per call. The state is the word at GAMEFLOWMANAGER + 0x68. A race goes
// through GAME_MODE_PRE_INTRO (8), GAME_MODE_INTRO (9), POST_INTRO (10) and
// INIT_COUNTDOWN (12) to COUNTDOWN_321 (13). INTRO stays while
// CameraSystem::CurrentCameraIsAtEndOfPath() (0x001ECB98) returns 0 and the
// skip byte at + 0xAE is 0. The exit (0x392044 to 0x392078) writes 1 to the
// byte at + 0x6C, 10 to the state word, 0 to the skip byte and 1 to the byte
// at CameraSystem + 0x900. INIT_COUNTDOWN lasts one call: it leaves when the
// byte at GlobalVars + 0x209 is 0, and MotorStorm::Update 0x004EBD84 writes
// that 0 once per session.
//
// Two rides end INTRO at ticks that differ (152 and 401 ticks after the
// placement on the grid, Deck, 2026-12-17). [INFERENCE] The path of the intro
// camera takes the time of the host. With the switch on, the wrapper of
// onMsgUpdate (motorstorm_countdown_time in src/motorstorm/frame_time.cpp)
// puts the four values back after each call that leaves INTRO, until n plan
// ticks passed since the entry into INTRO. base is the plan tick at the entry
// into INTRO. The plan tick is the counter of the [fid] lines
// (MS_FIDELITY_LOG=1). When the guest leaves INTRO at tick base + n or later,
// nothing is delayed. The guest writes the four values again at each later
// call, so the held write is not lost.
//
// A restart of the race goes from PRE_INTRO to POST_INTRO without INTRO, so
// the switch does nothing there.
//
// The header holds the rule. It reads and writes the guest memory through a
// class with read8, read32, write8 and write32, so scripts/check_load_hold.py
// runs it on a fake memory. The wrapper, the guard of the switch and the
// [loadhold] line are in src/motorstorm/frame_time.cpp.
#pragma once
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

namespace load_hold {

// Guest addresses and offsets of the debug ELF with TOC 0xE8A6C0.
constexpr std::uint32_t kCameraSystemPointerSlot = 0xE8965Cu; // TOC - 0x1064
constexpr std::uint32_t kFlowState = 0x68u;  // GAMEFLOWMANAGER: the state word
constexpr std::uint32_t kIntroDone = 0x6Cu;  // GAMEFLOWMANAGER: 1 after INTRO
constexpr std::uint32_t kSkipIntro = 0xAEu;  // GAMEFLOWMANAGER: the skip request
constexpr std::uint32_t kCameraCut = 0x900u; // CameraSystem: 1 after a cut
constexpr std::uint32_t kStateIntro = 9u;    // GAME_MODE_INTRO

// One line for each end of INTRO. signal_tick is the plan tick of the first
// exit of the guest, release_tick the tick of the exit that stays, held_ticks
// their difference, state the state after that call.
constexpr char kLineFormat[] =
    "[loadhold] signal_tick=%lld release_tick=%lld held_ticks=%lld state=%u\n";

// The value of MS_LOAD_HOLD_TICKS from its text. An unset value and 0 are
// off. Any other value is a positive integer.
inline long parse(const char* text) {
    if (!text || !std::strcmp(text, "0")) return 0;
    char* end = nullptr;
    const long value = std::strtol(text, &end, 10);
    if (value <= 0 || !end || *end)
        throw std::runtime_error("MS_LOAD_HOLD_TICKS must be an integer of 0 or more");
    return value;
}

// MS_LOAD_HOLD_TICKS=<n>: the number of plan ticks of the hold. Default off.
inline long ticks() {
    static const long value = parse(std::getenv("MS_LOAD_HOLD_TICKS"));
    return value;
}

// The four values that an exit of INTRO writes, from before the call.
struct Saved {
    std::uint32_t state;
    std::uint8_t introDone;
    std::uint8_t skipIntro;
    std::uint8_t cameraCut;
};

struct Result {
    bool held = false;  // The exit of this call is undone.
    bool ended = false; // INTRO ends in this call: print the line.
    std::int64_t signalTick = 0;
    std::int64_t releaseTick = 0;
    std::int64_t heldTicks = 0;
    std::uint32_t state = 0;
};

// The rule of one GAMEFLOWMANAGER. The wrapper calls save before the original
// call of onMsgUpdate and after after it, on the thread of the main timer.
class Hold {
  public:
    explicit Hold(long ticks) : ticks_(ticks) {}

    template <class Memory>
    Saved save(const Memory& memory, std::uint32_t self) const {
        return Saved{memory.read32(self + kFlowState), memory.read8(self + kIntroDone),
                     memory.read8(self + kSkipIntro),
                     memory.read8(cameraOf(memory) + kCameraCut)};
    }

    // tick is the plan tick of the call.
    template <class Memory>
    Result after(const Memory& memory, std::uint32_t self, const Saved& saved, std::int64_t tick) {
        Result result;
        if (ticks_ <= 0) return result;
        const auto now = memory.read32(self + kFlowState);
        if (saved.state != kStateIntro) {
            // Outside INTRO there is no base. The entry into INTRO sets it.
            base_ = now == kStateIntro ? tick : -1;
            signal_ = -1;
            return result;
        }
        // The call ran in INTRO. An entry that this wrapper did not see gives
        // the tick of the first call in INTRO as a late base.
        if (base_ < 0) base_ = tick;
        if (now == kStateIntro) return result;
        if (signal_ < 0) signal_ = tick;
        result.signalTick = signal_;
        result.releaseTick = tick;
        result.state = now;
        if (tick - base_ < ticks_) {
            // The hold: the four writes of the exit go back to their values of
            // before the call. The guest writes them again at the next call.
            memory.write32(self + kFlowState, saved.state);
            memory.write8(self + kIntroDone, saved.introDone);
            memory.write8(self + kSkipIntro, saved.skipIntro);
            memory.write8(cameraOf(memory) + kCameraCut, saved.cameraCut);
            result.held = true;
            return result;
        }
        result.ended = true;
        result.heldTicks = tick - signal_;
        base_ = -1;
        signal_ = -1;
        return result;
    }

  private:
    // g_pCameraSystem through its TOC slot.
    template <class Memory>
    static std::uint32_t cameraOf(const Memory& memory) {
        return memory.read32(memory.read32(kCameraSystemPointerSlot));
    }

    const long ticks_;
    std::int64_t base_ = -1;   // The plan tick at the entry into INTRO, -1 outside INTRO.
    std::int64_t signal_ = -1; // The plan tick of the first exit of the guest, -1 without one.
};

} // namespace load_hold
