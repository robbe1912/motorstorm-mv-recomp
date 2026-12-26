// Fixture of scripts/check_character_tick.py: src/motorstorm/character_tick.h
// with a stand-in of the lifted body and of the guest memory.
//
// The script selects the mode with the environment: MS_CHARACTER_PER_TICK,
// MS_CHARACTER_SYNC_PER_TICK, MS_FRAME_TICKS and MS_PHYSICS_HZ. A bad mode
// prints one `X message=` line.
// Each scenario of the switch on runs on a fresh thread: the state of the
// header is thread-local. stderr goes to the file of argv[1]; the fixture
// reads the [chartick] lines back. stdout holds one FAIL line per problem
// and PASS or FAIL.

#include "character_tick.h"

#include <cstdio>
#include <cstdlib>
#include <exception>
#include <fstream>
#include <string>
#include <thread>
#include <vector>

namespace {

// Guest memory. The TOC is 0x1000. *(TOC + 0x18BC) is 0x3000: the address of
// the pointer to the CharacterSystem. *(0x3000) is 0x3100: the CharacterSystem.
// *(TOC + 0x1878) is 0x3400: the ModuleManager. *(0x3404) is the
// MotorStormRender instance that the sync compares with.
constexpr std::uint32_t memory_bytes = 0x4000;
constexpr std::uint32_t toc = 0x1000, cell = 0x3000, character_system = 0x3100, other_system = 0x3200;
// The chain of the game: *(TOC + 0x1878) is the cell, *cell the ModuleManager,
// [ModuleManager + 4] the MotorStormRender (U002:218593, U001:82746).
constexpr std::uint32_t manager_cell = 0x3300, manager = 0x3400, render = 0x3500, other_render = 0x3600;
constexpr std::uint32_t race = 0x004EBF04, viewer_a = 0x004ECE98, viewer_b = 0x004ECEE8;
constexpr std::uint32_t sync_site = 0x00268710;
constexpr std::uint32_t entry_r1 = 0x7FF0, entry_r3 = 0x1111, entry_lr = 0xAAAA;
constexpr float a = 0.0333333f, b = 0.0333334f, c = 0.03f;
std::uint32_t guest[memory_bytes / 4];

// The lifted body. The stand-in records the call and overwrites its arguments
// and the volatile registers, as a lifted callee can.
struct Call {
    std::uint32_t self, flag;
    std::uint64_t stack;
    float dt;
    bool entry;
};
std::vector<Call> calls;
// The sync of the tick loop: the stand-in of the function that
// pose_interpolation.cpp captures (it runs the lifted
// MotorStormRender::SyncWorldTransforms). `order` holds S and C per tick.
struct SyncCall {
    std::uint32_t self;
    std::uint64_t stack;
    bool entry;
};
std::vector<SyncCall> syncs;
std::string order;
ppu_context* current_entry = nullptr;
const char* scenario = "";
unsigned natural = 0;  // calls of the game that ran
int failures = 0;
std::string path = "chartick-fixture.stderr";

void fail(const std::string& what) {
    ++failures;
    std::printf("FAIL %s: %s\n", scenario, what.c_str());
}

void body(ppu_context* ctx) {
    order += 'C';
    calls.push_back({static_cast<std::uint32_t>(ctx->gpr[3]), static_cast<std::uint32_t>(ctx->gpr[5]), ctx->gpr[1],
                     static_cast<float>(ctx->fpr[1]), ctx == current_entry});
    ctx->gpr[1] -= 0x100;
    ctx->gpr[2] = 0;
    ctx->gpr[3] = 0xDEADBEEFu;
    ctx->gpr[5] = 7;
    ctx->lr = 0x1234;
    ctx->fpr[1] = 0.0;
}

// The stand-in of the captured function of the sync. It reads r3 (the
// instance) and r2 (the TOC), and it overwrites the volatile registers.
void sync_body(ppu_context* ctx) {
    order += 'S';
    syncs.push_back({static_cast<std::uint32_t>(ctx->gpr[3]), ctx->gpr[1], ctx == current_entry});
    ctx->gpr[1] -= 0x80;
    ctx->gpr[2] = 0;
    ctx->gpr[3] = 0xFEEDFACEu;
    ctx->lr = 0x5678;
    ctx->fpr[1] = 0.0;
}

// The entry context of the thread, as the tick loop of vehicle_step_log.cpp
// sees it, and the frame time of the game.
ppu_context entry;
constexpr float frame_dt = 1.0f / 60.0f;

// The call of the game at `site`.
void game_call(std::uint32_t site) {
    entry.gpr[2] = toc;
    entry.gpr[3] = guest[cell / 4];
    entry.gpr[5] = 1;
    entry.fpr[1] = frame_dt;
    entry.lr = site;
    if (character_tick::skip(&entry, body)) return;
    ++natural;
}

// The sync of the game of the frame at the entry of its hook: the game calls
// MotorStormRender::SyncWorldTransforms with the instance `instance`.
void game_sync(std::uint32_t instance = render) {
    entry.gpr[2] = toc;
    entry.gpr[3] = instance;
    entry.lr = sync_site;
    character_tick::capture_sync(&entry, sync_body);
}

// One frame: the Havok entry, the ticks of the frame, the sync of the game,
// then the call of the game.
void frame(const std::vector<float>& seconds, bool call_of_game = true, std::uint32_t site = race,
           bool sync_of_game = true, std::uint32_t instance = render) {
    entry.gpr[1] = entry_r1;
    entry.gpr[2] = toc;
    entry.gpr[3] = entry_r3;
    entry.lr = entry_lr;
    entry.fpr[1] = frame_dt;
    // The entry of HavokUpdate.
    character_tick::frame();
    for (float second : seconds) {
        // The call site of the patch: after game_original_havok_update of the tick.
        character_tick::tick(&entry, second);
        if (entry.gpr[1] != entry_r1 || entry.gpr[2] != toc || entry.gpr[3] != entry_r3 || entry.lr != entry_lr
            || entry.fpr[1] != frame_dt)
            fail("a tick left other entry values in the context");
    }
    if (sync_of_game) game_sync(instance);
    if (call_of_game) game_call(site);
}

// The syncs of the tick loop must be one per entry of `instances`, each a
// call of the entry context to that instance.
void expect_syncs(const std::vector<std::uint32_t>& instances) {
    if (syncs.size() != instances.size()) {
        fail(std::to_string(syncs.size()) + " syncs of the tick loop, expected " + std::to_string(instances.size()));
        return;
    }
    for (std::size_t i = 0; i < instances.size(); ++i) {
        const SyncCall& call = syncs[i];
        if (call.self != instances[i] || call.stack != entry_r1 || !call.entry)
            fail("sync " + std::to_string(i) + " is not a call of the entry context to the instance of the game");
    }
}

// The per-tick calls must be `count` calls to the CharacterSystem `self` with
// these times.
void expect_calls(std::size_t count, std::uint32_t self, const std::vector<float>& seconds) {
    if (calls.size() != count) {
        fail(std::to_string(calls.size()) + " calls, expected " + std::to_string(count));
        return;
    }
    for (std::size_t i = 0; i < count; ++i) {
        const Call& call = calls[i];
        if (call.self != self || call.flag != 1 || call.stack != entry_r1 || !call.entry || call.dt != seconds[i]) {
            fail("call " + std::to_string(i) + " is not a call of the entry context to the character system");
            return;
        }
    }
}

void expect_natural(unsigned count) {
    if (natural != count) fail(std::to_string(natural) + " calls of the game ran, expected " + std::to_string(count));
}

struct Counts {
    std::uint64_t frames, ticks, calls, skipped, natural, stale, zero;
    std::uint32_t self;
};

// The counts of a scenario without a sync problem: each character update of
// the tick loop has one sync when the sync is on.
Counts plain(std::uint64_t frames, std::uint64_t ticks, std::uint64_t calls, std::uint64_t skipped,
             std::uint64_t natural, std::uint64_t stale, std::uint64_t zero, std::uint32_t self) {
    return {frames, ticks, calls, skipped, natural, stale, zero, self};
}

// The lines of the stderr file.
std::vector<std::string> stderr_lines() {
    std::ifstream file(path);
    std::vector<std::string> lines;
    std::string line;
    while (std::getline(file, line)) lines.push_back(line);
    return lines;
}

// The forced [chartick] line holds the counts of the scenario, and the header
// counts the same. Without `syncs`: each call has one sync when the sync is on.
// `r3` and `reference`: the values of the capture that the line must print
// (any value: the line must print the values of the header).
void expect_line(const Counts& wanted, std::uint64_t syncs = ~std::uint64_t{0}, std::uint64_t sync_stale = 0,
                 std::uint32_t r3 = ~std::uint32_t{0}, std::uint32_t reference = ~std::uint32_t{0}) {
    if (syncs == ~std::uint64_t{0}) syncs = character_tick::sync_on() ? wanted.calls : 0;
    character_tick::line(true);
    std::fflush(stderr);
    const auto lines = stderr_lines();
    if (lines.empty()) {
        fail("no [chartick] line");
        return;
    }
    const character_tick::State& s = character_tick::state();
    const std::uint64_t counted[] = {s.frames, s.ticks, s.calls, s.skipped, s.natural, s.stale, s.zero,
                                     s.syncs, s.sync_stale};
    const std::uint64_t expected[] = {wanted.frames, wanted.ticks, wanted.calls,  wanted.skipped,
                                      wanted.natural, wanted.stale,   wanted.zero,  syncs, sync_stale};
    const char* names[] = {"frames", "ticks", "calls", "skipped", "natural", "stale", "zero_dt", "syncs", "sync_stale"};
    const std::string& last = lines.back();
    std::string prefix = "[chartick] mode=on";
    if (last.compare(0, prefix.size(), prefix) != 0) {
        fail("the last [chartick] line is " + last);
        return;
    }
    for (std::size_t index = 0; index != 9; ++index) {
        const std::string name = names[index];
        const std::string key = " " + name + "=";
        const std::size_t at = last.find(key);
        if (at == std::string::npos) {
            fail("the [chartick] line has no " + name);
            return;
        }
        const std::uint64_t value = std::strtoull(last.c_str() + at + key.size(), nullptr, 10);
        if (value != expected[index]) fail(name + " is " + std::to_string(value) + " in the line, expected "
                                           + std::to_string(expected[index]));
        if (value != counted[index]) fail(name + " is " + std::to_string(value) + " in the line, and "
                                          + std::to_string(counted[index]) + " in the header");
    }
    const std::size_t at = last.find(" self=");
    if (at == std::string::npos) {
        fail("the [chartick] line has no self");
        return;
    }
    const unsigned self = std::strtoul(last.c_str() + at + 6, nullptr, 16);
    if (self != wanted.self || self != s.self) fail("self is not the CharacterSystem of the capture");
    // The diagnostic fields of the sync: r3, r2 and the word of the game for r3.
    const std::uint32_t header[] = {s.sync.self, s.sync.toc, s.sync.reference};
    const std::uint32_t wanted_sync[] = {r3, toc, reference};
    const char* sync_names[] = {"sync_r3", "sync_toc", "sync_ref"};
    for (std::size_t index = 0; index != 3; ++index) {
        const std::string key = std::string(" ") + sync_names[index] + "=";
        const std::size_t field = last.find(key);
        if (field == std::string::npos) {
            fail(std::string("the [chartick] line has no ") + sync_names[index]);
            continue;
        }
        const std::uint32_t value = std::strtoul(last.c_str() + field + key.size(), nullptr, 16);
        if (value != header[index])
            fail(std::string(sync_names[index]) + " is " + std::to_string(value) + " in the line, and "
                 + std::to_string(header[index]) + " in the header");
        if (wanted_sync[index] != ~std::uint32_t{0} && value != wanted_sync[index])
            fail(std::string(sync_names[index]) + " is " + std::to_string(value) + " in the line, expected "
                 + std::to_string(wanted_sync[index]));
    }
}

template <class Run>
void run(const char* name, Run scenario_run) {
    scenario = name;
    calls.clear();
    syncs.clear();
    order.clear();
    natural = 0;
    guest[cell / 4] = character_system;
    guest[(manager + 4) / 4] = render;
    const int before = failures;
    std::freopen(path.c_str(), "w", stderr);
    std::thread thread(scenario_run);
    thread.join();
    if (failures != before) std::printf("FAIL %s\n", name);
}

// The scenarios of the switch on. Each starts on a fresh thread, without a
// capture. `frame({})` is the frame that captures, except in `first frame`.
void scenarios_on() {
    current_entry = &entry;
    run("two ticks", [] {
        const float all[] = {a, b, a, c, c, c};
        frame({});
        frame({a, b});
        frame({a});
        frame({});
        frame({c, c, c});
        expect_calls(6, character_system, {all, all + 6});
        expect_natural(2);
        expect_line(plain(5, 6, 6, 3, 2, 0, 0, character_system));
    });
    run("first frame", [] {
        frame({a, b});
        frame({a, b});
        frame({});
        expect_calls(2, character_system, {a, b});
        expect_natural(2);
        expect_line(plain(3, 4, 2, 1, 2, 0, 0, character_system));
    });
    run("viewer", [] {
        frame({});
        frame({a, b}, false);
        game_call(viewer_a);
        game_call(viewer_b);
        frame({a});
        frame({});
        // The line counts the calls of the game at the race site: the two of the viewer are not there.
        expect_calls(3, character_system, {a, b, a});
        expect_natural(4);
        expect_line(plain(4, 3, 3, 1, 2, 0, 0, character_system));
    });
    run("stale", [] {
        frame({});
        guest[cell / 4] = other_system;
        frame({a, b});
        frame({a});
        frame({});
        expect_calls(1, other_system, {a});
        expect_natural(3);
        expect_line(plain(4, 3, 1, 1, 3, 1, 0, other_system));
    });
    run("zero dt", [] {
        frame({});
        frame({a, 0.0f});
        frame({0.0f});
        frame({});
        expect_calls(1, character_system, {a});
        expect_natural(3);
        expect_line(plain(4, 3, 1, 1, 3, 0, 2, character_system));
    });
    run("no call of the game", [] {
        frame({});
        frame({a, b});
        frame({a, b}, false);
        frame({});
        expect_calls(4, character_system, {a, b, a, b});
        expect_natural(2);
        expect_line(plain(4, 4, 4, 1, 2, 0, 0, character_system));
    });
    run("eight ticks", [] {
        frame({});
        frame({a, a, a, a, a, a, a, a});
        expect_calls(8, character_system, {a, a, a, a, a, a, a, a});
        expect_natural(1);
        expect_line(plain(2, 8, 8, 1, 1, 0, 0, character_system));
    });
    run("second thread", [] {
        frame({});
        std::thread other([] { frame({a, b}); });
        other.join();
        frame({a, b});
        expect_calls(2, character_system, {a, b});
        expect_natural(2);
        expect_line(plain(2, 2, 2, 1, 1, 0, 0, character_system));
    });
}

// The scenarios of the sync per tick (MS_CHARACTER_SYNC_PER_TICK=1). Each
// starts on a fresh thread. `frame({})` is the frame that captures.
void scenarios_sync() {
    run("sync order", [] {
        frame({});
        frame({a, b});
        frame({a});
        frame({});
        expect_calls(3, character_system, {a, b, a});
        expect_syncs({render, render, render});
        if (order != "SCSCSC") fail("the order of the tick loop is " + order + ", expected SCSCSC");
        expect_line(plain(4, 3, 3, 2, 2, 0, 0, character_system));
    });
    run("sync without a capture", [] {
        frame({}, true, race, false);
        frame({a, b}, true, race, false);
        frame({});
        expect_calls(2, character_system, {a, b});
        expect_syncs({});
        if (order != "CC") fail("the order of the tick loop is " + order + ", expected CC");
        expect_line(plain(3, 2, 2, 1, 2, 0, 0, character_system), 0, 0);
    });
    run("sync of another instance", [] {
        frame({});
        // The game called its sync with another instance than the word of
        // the game. The tick loop does not test the address: it syncs.
        frame({a, b}, true, race, true, other_render);
        frame({a});
        frame({});
        expect_calls(3, character_system, {a, b, a});
        // The game call at the race site adds no letter to `order`.
        expect_syncs({render, render, other_render});
        if (order != "SCSCSC") fail("the order of the tick loop is " + order + ", expected SCSCSC");
        expect_line(plain(4, 3, 3, 2, 2, 0, 0, character_system), 3, 0, render, render);
    });
    run("sync of an old capture", [] {
        // A capture holds for two frames. The third frame without a sync of
        // the game makes no sync and counts two stale ticks.
        frame({});
        frame({a}, true, race, false);
        frame({a}, true, race, false);
        frame({a, b}, true, race, false);
        expect_calls(4, character_system, {a, a, a, b});
        expect_syncs({render, render});
        if (order != "SCSCCC") fail("the order of the tick loop is " + order + ", expected SCSCCC");
        expect_line(plain(4, 4, 4, 3, 1, 0, 0, character_system), 2, 2);
    });
    run("sync capture each frame", [] {
        // Five frames with a sync of the game. The first frame has no
        // character capture, so its tick makes no update. The capture of each
        // frame after it holds for the ticks of the next frame only.
        for (int index = 0; index != 5; ++index) frame({a});
        expect_calls(4, character_system, {a, a, a, a});
        expect_syncs({render, render, render, render});
        if (order != "SCSCSCSC") fail("the order of the tick loop is " + order + ", expected SCSCSCSC");
        expect_line(plain(5, 5, 4, 4, 1, 0, 0, character_system), 4, 0);
    });
    run("sync line fields", [] {
        // The line prints r3, r2 and the word of the game for r3 of the
        // capture. Here r3 is not that word.
        frame({}, true, race, false);
        frame({a}, true, race, true, other_render);
        expect_line(plain(2, 1, 1, 1, 1, 0, 0, character_system), 0, 0, other_render, render);
    });
}

// The switch is off: the tick loop calls tick() and every call of the game
// runs. One [chartick] line per session. MS_CHARACTER_SYNC_PER_TICK=1 without
// the switch adds one [chartick] sync=ignored line.
void scenario_off() {
    current_entry = &entry;
    run("off", [] {
        for (unsigned round = 0; round != 13; ++round) {
            frame({a});
            frame({a});
            frame({a, b});
        }
        character_tick::line(false);
        character_tick::line(true);
        if (!calls.empty()) fail(std::to_string(calls.size()) + " calls with the switch off");
        expect_natural(39);
        if (!syncs.empty()) fail(std::to_string(syncs.size()) + " syncs with the switch off");
        std::vector<std::string> expected = {"[chartick] mode=off"};
        if (character_tick::sync_wanted()) expected.insert(expected.begin(), "[chartick] sync=ignored");
        // Linux buffers the reopened stderr: write the line before the file is read.
        std::fflush(stderr);
        const auto lines = stderr_lines();
        if (lines != expected) {
            fail(std::to_string(lines.size()) + " [chartick] lines with the switch off, expected "
                 + std::to_string(expected.size()));
            return;
        }
    });
}

}  // namespace

std::uint32_t vm_read32(std::uint32_t address) { return guest[address / 4]; }

int main(int argc, char** argv) {
    if (argc > 1) path = argv[1];
    guest[(toc + character_tick::system_cell) / 4] = cell;
    guest[cell / 4] = character_system;
    guest[(toc + character_tick::module_cell) / 4] = manager_cell;
    guest[manager_cell / 4] = manager;
    guest[(manager + 4) / 4] = render;
    if (!std::freopen(path.c_str(), "w", stderr)) return 2;
    try {
        const bool on = character_tick::on();
        const bool sync = character_tick::sync_on();
        std::printf("mode=%s sync=%s\n", on ? "on" : "off", sync ? "on" : "off");
        if (on) {
            scenarios_on();
            if (sync) scenarios_sync();
        } else {
            scenario_off();
        }
    } catch (const std::exception& error) {
        std::printf("X message=%s\n", error.what());
        return 0;
    }
    std::printf(failures ? "FAIL\n" : "PASS\n");
    return 0;
}
