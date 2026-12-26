/* The hold of the end of GAME_MODE_INTRO (MS_LOAD_HOLD_TICKS) on a fake game
 * flow and a fake guest memory.
 *
 * scripts/check_load_hold.py builds this file with src/motorstorm on the
 * include path and runs one mode per process:
 *
 *   load_hold_harness <mode>
 *
 * The fake onMsgUpdate is the model of GAMEFLOWMANAGER::onMsgUpdate for the
 * states PRE_INTRO (8), INTRO (9), POST_INTRO (10), INIT_COUNTDOWN (12) and
 * COUNTDOWN_321 (13). PRE_INTRO goes to INTRO or, after a restart of the
 * race, straight to POST_INTRO (0x391704, 0x391628). INTRO leaves when the
 * intro camera is at the end of its path or when the skip byte is set. That
 * exit writes the four values of the lifted code at 0x392044 to 0x392078.
 * The wrapper here has the order of motorstorm_countdown_time in
 * src/motorstorm/frame_time.cpp: save, the original call, after. The stores
 * of the fake guest code go directly into the memory. The reads and writes of
 * the hold are counted. The hold reads its switches from MS_LOAD_HOLD_TICKS
 * and MS_LOAD_HOLD_UNTIL.
 *
 * A mode prints the [loadhold] lines, then one line
 * `switch=<n> until=<n> writes=<n> state=<n> intro=<n> skip=<n> camera=<n>`,
 * then `MODE <mode> ok`. A failed check prints `FAIL <mode>: <check>` and
 * exits with 1. A bad value of a switch prints `ERROR <message>` and exits
 * with 1.
 *
 *   off       The switch is unset: the wrapper does not read or write.
 *   zero      0: the wrapper saves and checks each call. The hold is off.
 *   early     The exit comes 10 ticks after the entry, n is 30.
 *   edge      The exit comes at base + n.
 *   late      The exit comes after base + n.
 *   second    A second race with INTRO. The plan tick starts again.
 *   restart   PRE_INTRO goes to POST_INTRO: no INTRO, no hold.
 *   skip      The skip byte ends INTRO inside the hold.
 *   latebase  INTRO is entered before the first call of the wrapper.
 *   outside   A state change outside the wrapper ends INTRO. The second
 *             INTRO starts outside the wrapper too: the first call inside
 *             INTRO is its base.
 *   until     MS_LOAD_HOLD_UNTIL=45 alone: the exit passes at tick 45.
 *   until_late  MS_LOAD_HOLD_UNTIL=40 and the exit of the guest at tick 60:
 *             nothing is delayed.
 *   both      MS_LOAD_HOLD_TICKS=30 and MS_LOAD_HOLD_UNTIL=50: the exit
 *             passes at the later tick, 50.
 *   both_ticks  MS_LOAD_HOLD_TICKS=60 and MS_LOAD_HOLD_UNTIL=50: the exit
 *             passes at tick 70.
 *   zero_until  MS_LOAD_HOLD_UNTIL=0: off.
 *   value     The text of the two switches.
 */
#include "load_hold.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <map>

namespace {

// Sparse guest memory: one byte per address. A byte that was never written is 0.
std::map<std::uint64_t, std::uint8_t> memory;
// The reads and writes of the hold. The stores of the fake guest code are not
// counted.
unsigned reads = 0, writes = 0;
const char* mode = "";

// The access of the hold to the guest memory, in the form of GuestMemory of
// src/motorstorm/frame_time.cpp.
struct Memory {
    std::uint8_t read8(std::uint64_t address) const {
        ++reads;
        return memory[address];
    }
    std::uint32_t read32(std::uint64_t address) const {
        ++reads;
        std::uint32_t value = 0;
        for (unsigned i = 0; i < 4; ++i) value = value << 8 | static_cast<std::uint32_t>(memory[address + i]);
        return value;
    }
    void write8(std::uint64_t address, std::uint8_t value) const {
        ++writes;
        memory[address] = value;
    }
    void write32(std::uint64_t address, std::uint32_t value) const {
        ++writes;
        for (unsigned i = 0; i < 4; ++i)
            memory[address + 3 - i] = static_cast<std::uint8_t>(value >> (8 * i));
    }
};

// Guest addresses of the fake objects.
constexpr std::uint64_t self = 0x4000;           // GAMEFLOWMANAGER
constexpr std::uint64_t cameraVariable = 0x2000; // g_pCameraSystem
constexpr std::uint64_t cameraSystem = 0x3000;

std::uint8_t guest8(std::uint64_t address) { return memory[address]; }
std::uint32_t guest32(std::uint64_t address) {
    std::uint32_t value = 0;
    for (unsigned i = 0; i < 4; ++i) value = value << 8 | static_cast<std::uint32_t>(memory[address + i]);
    return value;
}
void store8(std::uint64_t address, std::uint8_t value) { memory[address] = value; }
void store32(std::uint64_t address, std::uint32_t value) {
    for (unsigned i = 0; i < 4; ++i)
        memory[address + 3 - i] = static_cast<std::uint8_t>(value >> (8 * i));
}

std::uint32_t flowState() { return guest32(self + load_hold::kFlowState); }
std::uint8_t intro() { return guest8(self + load_hold::kIntroDone); }
std::uint8_t skip() { return guest8(self + load_hold::kSkipIntro); }
std::uint8_t camera() { return guest8(cameraSystem + load_hold::kCameraCut); }

// The fake GAMEFLOWMANAGER::onMsgUpdate. One call is one step of the flow.
struct Flow {
    std::int64_t endOfPath = 60; // The first tick at which the intro camera is at its end.
    bool restart = false;        // PRE_INTRO goes to POST_INTRO without INTRO.

    void onMsgUpdate(std::int64_t tick) const {
        const auto state = flowState();
        if (state == 8) {
            // PRE_INTRO: the skip byte (0x3912xx), then 0x391704 and 0x39171C,
            // or 0x391628 after a restart.
            store8(self + load_hold::kSkipIntro, 0);
            store8(cameraSystem + load_hold::kCameraCut, 1);
            store32(self + load_hold::kFlowState, restart ? 10u : 9u);
        } else if (state == 9) {
            // INTRO: 0x392028 (the path), 0x39203C (the skip byte).
            const bool atEnd = tick >= endOfPath;
            const bool skipped = guest8(self + load_hold::kSkipIntro) != 0;
            if (!atEnd && !skipped) return;
            // The exit: 0x392054, 0x39205C, 0x392060 and 0x392074.
            store8(self + load_hold::kIntroDone, 1);
            store32(self + load_hold::kFlowState, 10u);
            store8(self + load_hold::kSkipIntro, 0);
            store8(cameraSystem + load_hold::kCameraCut, 1);
        }
    }
};

// The order of motorstorm_countdown_time for the hold.
struct Wrapper {
    load_hold::Hold hold{load_hold::ticks(), load_hold::until()};
    void call(const Flow& flow, std::int64_t tick) {
        const Memory access;
        const auto saved = hold.save(access, self);
        flow.onMsgUpdate(tick);
        const auto result = hold.after(access, self, saved, tick);
        if (result.ended)
            std::printf(load_hold::kLineFormat, static_cast<long long>(result.signalTick),
                        static_cast<long long>(result.releaseTick),
                        static_cast<long long>(result.heldTicks), result.state,
                        static_cast<long long>(result.until), static_cast<long long>(result.entryTick));
    }
};

void check(bool condition, const char* what) {
    if (condition) return;
    std::printf("FAIL %s: %s\n", mode, what);
    std::exit(1);
}

// A fresh GAMEFLOWMANAGER in one state. onMsgFinalise (0x38EB60) sets the
// byte at + 0x6C.
void initial(std::uint32_t state) {
    memory.clear();
    reads = writes = 0;
    store32(load_hold::kCameraSystemPointerSlot, cameraVariable);
    store32(cameraVariable, cameraSystem);
    store8(self + load_hold::kIntroDone, 1);
    store8(self + load_hold::kSkipIntro, 0);
    store8(cameraSystem + load_hold::kCameraCut, 0);
    store32(self + load_hold::kFlowState, state);
}

void receipt() {
    std::printf("switch=%ld until=%ld writes=%u state=%u intro=%u skip=%u camera=%u\n",
                load_hold::ticks(), load_hold::until(), writes, flowState(), intro(), skip(), camera());
    std::printf("MODE %s ok\n", mode);
}

// PRE_INTRO begins at a tick: the state before is 7.
void enterPreIntro(std::int64_t tick, std::int64_t now) {
    if (tick == now) store32(self + load_hold::kFlowState, 8);
}

// The exit of INTRO that the hold undoes: the four values of before the call.
void heldCall(unsigned introValue, unsigned skipValue, unsigned cameraValue) {
    check(flowState() == 9, "the state stays 9 in the hold");
    check(intro() == introValue, "the byte at + 0x6C is put back");
    check(skip() == skipValue, "the skip byte is put back");
    check(camera() == cameraValue, "the camera byte is put back");
}

// After the release: the four writes of the exit stay, and no write follows.
// The wrapper printed the line at the release.
void releasedCall(std::int64_t writesAtRelease) {
    check(flowState() == 10, "the state is 10 after the release");
    check(intro() == 1 && skip() == 0 && camera() == 1, "the four writes of the exit stay");
    check(writes == static_cast<unsigned>(writesAtRelease), "no write after the release");
}

void run() {
    Flow flow;
    Wrapper wrapper;
    if (!std::strcmp(mode, "off")) {
        initial(8);
        check(load_hold::ticks() == 0, "off: the switch is off");
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            flow.onMsgUpdate(tick); // The wrapper does not save.
            check(flowState() == (tick < 60 ? 9u : 10u), "off: the exit at the end of the path");
        }
        check(reads == 0 && writes == 0, "off: no guest write changes");
    } else if (!std::strcmp(mode, "zero")) {
        initial(8);
        check(load_hold::ticks() == 0, "zero: the switch is off");
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            wrapper.call(flow, tick);
            check(flowState() == (tick < 60 ? 9u : 10u), "zero: the exit at the end of the path");
        }
        check(writes == 0, "zero: the hold does not write");
    } else if (!std::strcmp(mode, "early")) {
        // The entry into INTRO at tick 10, the end of the path at tick 20. The
        // guest changes bytes during the hold (the camera at tick 15, the byte
        // at + 0x6C at tick 16, the skip byte at tick 21), so each put-back is
        // visible.
        initial(7);
        Flow intro; intro.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            enterPreIntro(tick, 10);
            if (tick == 15) store8(cameraSystem + load_hold::kCameraCut, 0);
            if (tick == 16) store8(self + load_hold::kIntroDone, 0);
            if (tick == 21) store8(self + load_hold::kSkipIntro, 1);
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "early: the state before PRE_INTRO");
            else if (tick < 20) check(flowState() == 9 && writes == 0, "early: INTRO before the exit");
            else if (tick == 20) heldCall(0, 0, 0);
            else if (tick < 40) {
                heldCall(0, 1, 0);
                check(writes == static_cast<unsigned>(4 * (tick - 19)), "early: four writes per held call");
            }
        }
        releasedCall(80);
    } else if (!std::strcmp(mode, "edge")) {
        // The end of the path at tick 40: base + n. Nothing is delayed.
        initial(7);
        Flow intro; intro.endOfPath = 40;
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(intro, tick);
            check(flowState() == (tick < 10 ? 7u : tick < 40 ? 9u : 10u), "edge: the exit at base + n");
        }
        check(writes == 0, "edge: no write");
        releasedCall(0);
    } else if (!std::strcmp(mode, "late")) {
        // The end of the path at tick 55: after base + n.
        initial(7);
        Flow intro; intro.endOfPath = 55;
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(intro, tick);
            check(flowState() == (tick < 10 ? 7u : tick < 55 ? 9u : 10u), "late: the exit after base + n");
        }
        check(writes == 0, "late: no write");
        releasedCall(0);
    } else if (!std::strcmp(mode, "second")) {
        // The first race: the entry at tick 10, the end of the path at tick 20,
        // the release at tick 40. INIT_COUNTDOWN comes at tick 41.
        initial(7);
        Flow race; race.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 43; ++tick) {
            enterPreIntro(tick, 10);
            if (tick == 41) store32(self + load_hold::kFlowState, 12);
            wrapper.call(race, tick);
            check(flowState() == (tick < 10 ? 7u : tick < 40 ? 9u : tick < 41 ? 10u : 12u),
                  "second: the first race");
        }
        check(writes == 80, "second: the hold of the first race");
        // The second race: the counter of the [fid] lines starts at 0 at the
        // countdown end. The entry at tick 7, the end of the path at tick 12.
        race.endOfPath = 12;
        for (std::int64_t tick = 0; tick <= 50; ++tick) {
            enterPreIntro(tick, 7);
            wrapper.call(race, tick);
            if (tick < 7) check(flowState() == 12 && writes == 80, "second: INIT_COUNTDOWN");
            else if (tick < 12) check(flowState() == 9 && writes == 80, "second: INTRO of the second race");
            else if (tick < 37) {
                heldCall(1, 0, 1);
                check(writes == static_cast<unsigned>(80 + 4 * (tick - 11)), "second: four writes per held call");
            }
        }
        releasedCall(180);
    } else if (!std::strcmp(mode, "restart")) {
        // PRE_INTRO goes to POST_INTRO. No call runs in INTRO.
        initial(7);
        Flow again; again.restart = true;
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(again, tick);
            check(flowState() == (tick < 10 ? 7u : 10u), "restart: PRE_INTRO goes to POST_INTRO");
        }
        store32(self + load_hold::kFlowState, 12);
        wrapper.call(again, 61);
        store32(self + load_hold::kFlowState, 13);
        wrapper.call(again, 62);
        check(flowState() == 13, "restart: the countdown");
        check(writes == 0, "restart: no write");
    } else if (!std::strcmp(mode, "skip")) {
        // The path never ends. ForwardEvent (0x38D0B0) sets the skip byte at
        // tick 15, outside the wrapper.
        initial(7);
        Flow intro; intro.endOfPath = INT64_MAX;
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            enterPreIntro(tick, 10);
            if (tick == 15) store8(self + load_hold::kSkipIntro, 1);
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "skip: the state before PRE_INTRO");
            else if (tick < 15) check(flowState() == 9 && skip() == 0, "skip: INTRO before the skip");
            else if (tick < 40) {
                check(flowState() == 9 && skip() == 1, "skip: the exit by the skip is undone");
                check(writes == static_cast<unsigned>(4 * (tick - 14)), "skip: four writes per held call");
            }
        }
        releasedCall(100);
    } else if (!std::strcmp(mode, "latebase")) {
        // INTRO is entered before the first call of the wrapper. The first
        // call in INTRO is at tick 50, the end of the path at tick 60.
        initial(9);
        Flow intro; intro.endOfPath = 60;
        for (std::int64_t tick = 50; tick <= 90; ++tick) {
            wrapper.call(intro, tick);
            if (tick < 60) check(flowState() == 9 && writes == 0, "latebase: INTRO before the exit");
            else if (tick < 80) {
                check(flowState() == 9 && camera() == 0 && writes == static_cast<unsigned>(4 * (tick - 59)),
                      "latebase: the exit is undone");
            }
        }
        releasedCall(80);
    } else if (!std::strcmp(mode, "outside")) {
        // The first INTRO: the entry at tick 10, the end of the path at tick
        // 20, the hold from tick 20. At tick 25 a state change outside the
        // wrapper ends INTRO. The second INTRO starts at tick 100 outside the
        // wrapper: its end of the path is tick 110.
        initial(7);
        Flow intro; intro.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 139; ++tick) {
            enterPreIntro(tick, 10);
            if (tick == 25) store32(self + load_hold::kFlowState, 12);
            if (tick == 100) store32(self + load_hold::kFlowState, 9);
            if (tick == 100) intro.endOfPath = 110;
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "outside: the state before PRE_INTRO");
            else if (tick < 20) check(flowState() == 9 && writes == 0, "outside: INTRO before the exit");
            else if (tick < 25) check(flowState() == 9 && writes == static_cast<unsigned>(4 * (tick - 19)),
                                      "outside: the exit is undone");
            else if (tick < 100) check(flowState() == 12 && writes == 20, "outside: the state outside the wrapper");
            else if (tick < 110) check(flowState() == 9 && writes == 20, "outside: the second INTRO");
            else if (tick < 130) check(flowState() == 9 && writes == static_cast<unsigned>(20 + 4 * (tick - 109)),
                                       "outside: the second exit is undone");
        }
        releasedCall(100);
    } else if (!std::strcmp(mode, "until")) {
        // MS_LOAD_HOLD_UNTIL=45 alone. The entry into INTRO at tick 10, the
        // end of the path at tick 20. The exit passes at tick 45.
        initial(7);
        Flow intro; intro.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 70; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "until: the state before PRE_INTRO");
            else if (tick < 20) check(flowState() == 9 && writes == 0, "until: INTRO before the exit");
            else if (tick < 45) {
                heldCall(1, 0, 1);
                check(writes == static_cast<unsigned>(4 * (tick - 19)), "until: four writes per held call");
            }
        }
        releasedCall(100);
    } else if (!std::strcmp(mode, "until_late")) {
        // MS_LOAD_HOLD_UNTIL=40. INTRO starts before the first call of the
        // wrapper, at tick 50. The end of the path at tick 60: the exit
        // passes at once. Nothing is delayed.
        initial(9);
        Flow intro; intro.endOfPath = 60;
        for (std::int64_t tick = 50; tick <= 90; ++tick) {
            wrapper.call(intro, tick);
            check(flowState() == (tick < 60 ? 9u : 10u), "until_late: the exit after the tick of the switch");
        }
        check(writes == 0, "until_late: no write");
        releasedCall(0);
    } else if (!std::strcmp(mode, "both")) {
        // MS_LOAD_HOLD_TICKS=30 and MS_LOAD_HOLD_UNTIL=50. The entry at tick
        // 10, the end of the path at tick 20. base + n is 40, until is 50:
        // the exit passes at tick 50.
        initial(7);
        Flow intro; intro.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 70; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "both: the state before PRE_INTRO");
            else if (tick < 20) check(flowState() == 9 && writes == 0, "both: INTRO before the exit");
            else if (tick < 50) {
                heldCall(1, 0, 1);
                check(writes == static_cast<unsigned>(4 * (tick - 19)), "both: four writes per held call");
            }
        }
        releasedCall(120);
    } else if (!std::strcmp(mode, "both_ticks")) {
        // MS_LOAD_HOLD_TICKS=60 and MS_LOAD_HOLD_UNTIL=50. The entry at tick
        // 10, the end of the path at tick 20. base + n is 70, until is 50:
        // the exit passes at tick 70.
        initial(7);
        Flow intro; intro.endOfPath = 20;
        for (std::int64_t tick = 0; tick <= 90; ++tick) {
            enterPreIntro(tick, 10);
            wrapper.call(intro, tick);
            if (tick < 10) check(flowState() == 7, "both_ticks: the state before PRE_INTRO");
            else if (tick < 20) check(flowState() == 9 && writes == 0, "both_ticks: INTRO before the exit");
            else if (tick < 70) {
                heldCall(1, 0, 1);
                check(writes == static_cast<unsigned>(4 * (tick - 19)), "both_ticks: four writes per held call");
            }
        }
        releasedCall(200);
    } else if (!std::strcmp(mode, "zero_until")) {
        initial(8);
        check(load_hold::until() == 0, "zero_until: the switch is off");
        for (std::int64_t tick = 0; tick <= 60; ++tick) {
            wrapper.call(flow, tick);
            check(flowState() == (tick < 60 ? 9u : 10u), "zero_until: the exit at the end of the path");
        }
        check(writes == 0, "zero_until: the hold does not write");
    } else if (!std::strcmp(mode, "value")) {
        const char* texts[] = {nullptr, "0", "7", "30", " 5", "", "abc", "-3", "1x", "5 "};
        const char* names[] = {"MS_LOAD_HOLD_TICKS", "MS_LOAD_HOLD_UNTIL"};
        for (const char* name : names) {
            for (const char* text : texts) {
                try {
                    std::printf("[%s %s] %ld\n", name, text ? text : "<unset>", load_hold::parse(text, name));
                } catch (const std::exception& error) {
                    std::printf("[%s %s] %s\n", name, text ? text : "<unset>", error.what());
                }
            }
        }
    } else {
        std::printf("FAIL %s: unknown mode\n", mode);
        std::exit(2);
    }
    receipt();
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) {
            std::printf("usage: load_hold_harness <mode>\n");
            return 2;
        }
        mode = argv[1];
        run();
    } catch (const std::exception& error) {
        std::printf("ERROR %s\n", error.what());
        return 1;
    }
    return 0;
}
