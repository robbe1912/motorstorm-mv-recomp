// Fixture of scripts/check_death_cam.py: the death cam switch and the death cam
// log of src/motorstorm/frame_time.cpp on sparse guest memory and a fake clock.
#include "ppu_recomp.h"

#include <chrono>
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

void motorstorm_countdown_time(ppu_context *);
void motorstorm_frame_time(ppu_context *);

// Sparse guest memory: one byte for each address. A byte that was never written
// is 0.
static std::map<std::uint64_t, std::uint8_t> memory;
// Number of stores of the native under test to each address. Stores of the
// fake guest code are not counted.
static std::map<std::uint64_t, unsigned> written;

template <unsigned Size> static std::uint64_t load(std::uint64_t address) {
    std::uint64_t value = 0;
    for (unsigned i = 0; i < Size; ++i)
        value |= std::uint64_t(memory[address + i]) << (8 * i);
    return value;
}
template <unsigned Size> static void store(std::uint64_t address, std::uint64_t value) {
    for (unsigned i = 0; i < Size; ++i)
        memory[address + i] = static_cast<std::uint8_t>(value >> (8 * i));
}

std::uint32_t vm_read32(std::uint64_t address) { return static_cast<std::uint32_t>(load<4>(address)); }
std::uint8_t vm_read8(std::uint64_t address) { return static_cast<std::uint8_t>(load<1>(address)); }
std::uint64_t vm_read64(std::uint64_t address) { return load<8>(address); }
void vm_write8(std::uint64_t address, std::uint8_t value) {
    ++written[address];
    store<1>(address, value);
}
void vm_write32(std::uint64_t address, std::uint32_t value) {
    ++written[address];
    store<4>(address, value);
}
void vm_write64(std::uint64_t address, std::uint64_t value) {
    ++written[address];
    store<8>(address, value);
}

static float asFloat(std::uint64_t bits) {
    float value = 0.0f;
    const auto narrow = static_cast<std::uint32_t>(bits);
    std::memcpy(&value, &narrow, sizeof(value));
    return value;
}

// Guest addresses of the debug ELF. TimeMode A is GlobalVars + 0x00: +0x00 the
// fixed step in microseconds, +0x08 the minimum interval, +0x14 the float time rate,
// +0x1C the step mode. T1 is GlobalVars + 0x50 and uses TimeMode A. T3 is
// GlobalVars + 0x90. g_pAIRaceGod points to AIRaceGod; +0x124 holds the death
// cam action of the race god. The action holds its state in +0x74 and the T3
// total of the start of the state in +0x90.
static const std::uint64_t globalVarsPointerSlot = 0xE829CC;
static const std::uint64_t globalVarsPointer = 0x10138E40;
static const std::uint64_t globalVars = 0x0FEFFC28;
static const std::uint64_t modeStep = globalVars + 0x00;
static const std::uint64_t modeStepScaled = globalVars + 0x08;
static const std::uint64_t modeRate = globalVars + 0x14;
static const std::uint64_t modeStepMode = globalVars + 0x1C;
static const std::uint64_t mainTimerMode = globalVars + 0x50 + 0x18;
static const std::uint64_t mainTimerTotal = globalVars + 0x50 + 0x08;
static const std::uint64_t mainTimerStep = globalVars + 0x50 + 0x10;
static const std::uint64_t realTimerTotal = globalVars + 0x90 + 0x08;
static const std::uint64_t airaceGodPointer = 0x10138DD0;
static const std::uint64_t airaceGod = 0x20001000;
static const std::uint64_t raceGodDeathCam = airaceGod + 0x124;
static const std::uint64_t deathCam = 0x20002000;
static const std::uint64_t deathCamState = deathCam + 0x74;
static const std::uint64_t deathCamStateStart = deathCam + 0x90;

static const std::int64_t stepUs = 16666;
static const std::int64_t frameUs = 33333;
// The frame of the store of the hold rate (GagActionDeathCam::Update 0x19A75C)
// and the frame of the store of the destructor (0x19ADE4).
static const int holdFrame = 10;
static const int endFrame = 60;
static const int frames = 120;
// T3 total of the start of the death cam state of the log modes.
static const std::int64_t stateStartUs = 500000;

// TimeMode::SetTimeRate 0x672E68 with updateValues 0x672CC8: the float rate,
// then the step as float times the rate in +0x08, then 0 in +0x08. The last
// store is the path of updateValues for a mode without a forced minimum
// interval (+0x21 is 0): the value of +0x08 does not depend on the rate.
static void setTimeRate(float rate) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &rate, sizeof(bits));
    store<4>(modeRate, bits);
    const auto scaled = static_cast<std::int64_t>(static_cast<float>(stepUs) * rate);
    store<8>(modeStepScaled, static_cast<std::uint64_t>(scaled));
    store<8>(modeStepScaled, 0);
}

// The rate and the scaled step of TimeMode A at the entry of each frame.
static std::vector<float> rateAtEntry;
static std::vector<std::int64_t> scaledAtEntry;
// Native stores to the rate and to the minimum interval before each frame.
static std::vector<unsigned> rateStoresAtEntry;
static std::vector<unsigned> scaledStoresAtEntry;
// The game stores the hold rate one time (the hold of state 3) or at the end
// of each frame of the hold (as the ramp of state 2 does): mode full-rate-repeat.
static bool repeatHold = false;

static unsigned stores(std::uint64_t address);

void game_original_application_processing(ppu_context *) {
    rateStoresAtEntry.push_back(stores(modeRate));
    scaledStoresAtEntry.push_back(stores(modeStepScaled));
    rateAtEntry.push_back(asFloat(load<4>(modeRate)));
    scaledAtEntry.push_back(static_cast<std::int64_t>(load<8>(modeStepScaled)));
    const int frame = static_cast<int>(rateAtEntry.size()) - 1;
    const bool repeat = repeatHold && frame > holdFrame && frame < endFrame;
    if (frame == holdFrame || repeat)
        setTimeRate(0.2f);
    if (frame == endFrame)
        setTimeRate(1.0f);
    // Timer::Step 0x6737FC on T1: time rate x measured time. T3 steps too.
    const auto step = static_cast<std::int64_t>(
        static_cast<double>(asFloat(load<4>(modeRate))) * static_cast<double>(frameUs));
    store<8>(mainTimerStep, static_cast<std::uint64_t>(step));
    store<8>(mainTimerTotal, load<8>(mainTimerTotal) + static_cast<std::uint64_t>(step));
    store<8>(realTimerTotal, load<8>(realTimerTotal) + static_cast<std::uint64_t>(frameUs));
}
void game_original_game_flow_update(ppu_context *) {}
// evo::math::SeedRandomNumberGenerator 0x0067A8BC: the switch is off here.
void func_0067A8BC(ppu_context *) {}

// Clock of the fixture build of the native (MOTORSTORM_FRAME_TIME_FIXTURE).
static std::chrono::steady_clock::time_point fakeTime =
    std::chrono::steady_clock::time_point{} + std::chrono::seconds(5);
std::chrono::steady_clock::time_point motorstorm_frame_time_fixture_now() { return fakeTime; }
void motorstorm_frame_time_fixture_wait(std::int64_t us) {
    fakeTime += std::chrono::microseconds(us);
}

// Failures go to stdout: the log modes hold the stderr of the native in a file.
static void check(bool condition, const char *message) {
    if (!condition) {
        std::fprintf(stdout, "FAIL %s\n", message);
        std::exit(1);
    }
}

static unsigned stores(std::uint64_t address) {
    const auto found = written.find(address);
    return found == written.end() ? 0 : found->second;
}

static void expectRate(int frame, float rate, std::int64_t interval) {
    check(rateAtEntry[frame] == rate, "time rate of TimeMode A at the entry of a frame");
    check(scaledAtEntry[frame] == interval, "minimum interval of TimeMode A at the entry of a frame");
}

// The game holds TimeMode A at 0.2 from the frame after the hold frame to the
// end frame. The native stores nothing to the rate and to the minimum interval.
static void expectHold() {
    for (int frame = 0; frame <= holdFrame; ++frame)
        expectRate(frame, 1.0f, 0);
    for (int frame = holdFrame + 1; frame <= endFrame; ++frame)
        expectRate(frame, 0.2f, 0);
    for (int frame = endFrame + 1; frame < frames; ++frame)
        expectRate(frame, 1.0f, 0);
    check(stores(modeRate) == 0 && stores(modeStepScaled) == 0,
          "the native stores nothing to TimeMode A");
}

// MS_DEATH_CAM_SLOWMO=0: the native sets the rate to 1.0 at the entry of each
// frame after a store of the game. It stores nothing while the rate is 1.0 and
// nothing to the minimum interval.
static void expectFullRate(bool repeat) {
    for (int frame = 0; frame < frames; ++frame) {
        expectRate(frame, 1.0f, 0);
        // Stores of the native before the frame: one after each store of the
        // game at the end of the frames holdFrame to endFrame - 1.
        const int gameStores = std::min(std::max(frame - holdFrame, 0), endFrame - holdFrame);
        const unsigned wanted = repeat ? static_cast<unsigned>(gameStores) : frame > holdFrame ? 1u : 0u;
        check(rateStoresAtEntry[frame] == wanted,
              "one store of the rate after each store of the game");
        check(scaledStoresAtEntry[frame] == 0, "no store of the minimum interval");
    }
}

static int run(int argc, char **argv) {
    check(argc == 2, "one mode");
    const std::string mode = argv[1];
    repeatHold = mode == "full-rate-repeat";
    store<4>(globalVarsPointerSlot, globalVarsPointer);
    store<4>(globalVarsPointer, globalVars);
    store<8>(modeStep, static_cast<std::uint64_t>(stepUs));
    setTimeRate(1.0f);
    store<4>(modeStepMode, 1);
    store<4>(mainTimerMode, globalVars);
    store<4>(airaceGodPointer, airaceGod);
    if (mode == "log-keep" || mode == "log-full-rate") {
        // The race god holds a death cam action in state 3 (hold). Its state
        // started at T3 total stateStartUs.
        store<4>(raceGodDeathCam, deathCam);
        store<4>(deathCamState, 3);
        store<8>(deathCamStateStart, static_cast<std::uint64_t>(stateStartUs));
    }
    for (int frame = 0; frame < frames; ++frame) {
        fakeTime += std::chrono::microseconds(frameUs);
        ppu_context context{};
        motorstorm_frame_time(&context);
    }
    check(static_cast<int>(rateAtEntry.size()) == frames, "one frame function call per frame");
    if (mode == "keep")
        expectHold();
    else if (mode == "full-rate" || mode == "full-rate-repeat")
        expectFullRate(repeatHold);
    else
        check(mode == "log-keep" || mode == "log-full-rate" || mode == "log-none", "known mode");
    std::printf("OK %s\n", mode.c_str());
    return 0;
}

// A switch with a value other than 0 or 1 throws: the message goes to stdout.
int main(int argc, char **argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception &error) {
        std::fprintf(stdout, "FAIL %s\n", error.what());
        return 1;
    }
}
