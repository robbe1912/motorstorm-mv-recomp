// Fixture of scripts/check_update_per_tick.py: src/motorstorm/update_per_tick.h
// and update_per_tick.cpp with a stand-in of the lifted update and of the
// guest memory.
//
// The script selects the mode with the environment: UPT_CASE,
// MS_UPDATE_PER_TICK, MS_UPDATE_LOG, MS_FRAME_TICKS and MS_PHYSICS_HZ. A bad
// mode prints one `X message=` line. stdout holds the [update] lines, one
// FAIL line per problem, and PASS or FAIL. The setup puts the game in the
// race; the cases load and fallline set the state Load, and window sets each
// state of the game flow in turn.
//
// Each game frame enters the wrapper as ConstructManager::Update 0x004E78F0
// does: with the construct in r3. The stand-in of the lifted update behaves
// like the lifted body at its return: it leaves the r3 of its last call, the
// Timer of the game flow manager. The cases two and argument need each pass
// to enter the lifted update with the construct.

#include "ppu_recomp.h"  // the stand-in
#include "update_per_tick.h"
#include "physics_clock.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <map>
#include <string>
#include <vector>

namespace {

// Guest memory, in words at a byte address. *(TOC + 0x19C8) is the address of
// GlobalVars. The step of T1 is at GlobalVars + 0x60, the cell of the time
// mode at +0x68, the pause byte at +0x6C. The time rate is at TimeMode + 0x14.
// The three 1/30 s words are at the addresses of frame_time.cpp.
std::map<std::uint32_t, std::uint64_t> memory;
constexpr std::uint32_t toc = 0xE8A6C0u, globals = 0x1000u, mode = 0x2000u;
constexpr std::uint32_t globals_cell = 0x900u;  // the word of g_pGlobalVars: *(TOC + 0x19C8)
constexpr std::uint32_t t1_step = globals + 0x60u, mode_cell = globals + 0x68u, pause = globals + 0x6Cu;
constexpr std::uint32_t words[] = {0xE87558u, 0xE8F2B8u, 0xE8E314u};
// The window of the race. The MotorStorm construct (gpr[3]) holds the game
// flow manager at +0x48; the state of the game flow is at manager + 0x68. The
// construct holds its vtable pointer at +0 (0x10065F40, the vtable of
// MotorStorm). The Timer of the game flow manager is at manager + 0x30.
constexpr std::uint32_t construct = 0x4000u, flow = 0x3000u, flow_state = flow + 0x68u;
constexpr std::uint32_t motorstorm_vtable = 0x10065F40u, flow_timer = flow + 0x30u;
constexpr std::uint64_t race = 14, countdown = 13, load = 12, after_race = 15;
// The words of a frame of two ticks: the step and 2 / 30 s.
constexpr std::uint64_t frame_step = 66667u;
constexpr std::uint32_t frame_word = 0x3D088889u;
constexpr float first = 0.031f, tick = 1.0f / 30.0f;

struct Call {
    std::uint32_t construct;  // r3 at the entry of the lifted update
    float dt;
    bool pass_active, later_pass;
    unsigned entry_ticks;
    float entry_seconds;
    std::uint64_t t1_step;
    std::uint32_t word;
    unsigned presses;  // the one-frame button flags: 1 the reset, 2 the end of the crash view
};
std::vector<Call> calls;
std::vector<std::string> order;  // open, body and publish, as they come
unsigned opens = 0, publishes = 0, published_ticks = 0;
std::uint64_t now_us = 0;
bool hooks = false;  // the body calls the wrappers of its systems
unsigned problems = 0;

std::uint32_t bits(float value) {
    std::uint32_t result = 0;
    std::memcpy(&result, &value, sizeof(result));
    return result;
}

#define CHECK(condition)                                                                  \
    do {                                                                                  \
        if (!(condition)) {                                                               \
            ++problems;                                                                   \
            std::printf("FAIL %d %s\n", __LINE__, #condition);                            \
        }                                                                                 \
    } while (false)

void setup() {
    memory.clear();
    calls.clear();
    order.clear();
    opens = publishes = published_ticks = 0;
    now_us = 0;
    hooks = false;
    physics_clock::resetFrame();
    memory[toc + 0x19C8u] = globals_cell;  // the slot holds the address of the word of g_pGlobalVars
    memory[globals_cell] = globals;
    memory[mode_cell] = mode;
    memory[mode + 0x14u] = 0x3F800000u;  // time rate 1.0
    memory[t1_step] = frame_step;
    for (const auto word : words) memory[word] = frame_word;
    memory[construct] = motorstorm_vtable;
    memory[construct + 0x48u] = flow;
    memory[flow_state] = race;  // in the race unless the case sets another state
}

// The plan of the frame before, as keepPlan leaves it.
void plan(unsigned ticks) {
    physics_clock::FramePlan item;
    item.ticks = ticks;
    item.frameUs = ticks * physics_clock::tickUs;
    item.firstSeconds = first;
    item.tickSeconds = tick;
    physics_clock::give_back(item);
}

ppu_context context() { return ppu_context{}; }

// One game frame. ConstructManager::Update 0x004E78F0 enters the lifted update
// with the construct in r3 at each frame.
void frame(ppu_context& ctx, float dt) {
    ctx.gpr[2] = toc;
    ctx.gpr[3] = construct;
    ctx.fpr[1] = dt;
    update_per_tick::run(&ctx, dt);
}

void words_of_the_frame(const char* what) {
    CHECK(vm_read64(t1_step) == frame_step);
    for (const auto word : words) CHECK(vm_read32(word) == frame_word);
    (void)what;
}

bool same_order(std::vector<std::string> expected) { return order == expected; }

// The switch is off: the update of the game runs as before the switch.
void case_off() {
    setup();
    plan(2);
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) {
        CHECK(calls[0].dt == 0.0667f);
        CHECK(!calls[0].pass_active && !calls[0].later_pass);
        CHECK(calls[0].entry_ticks == 2);  // the Havok entry takes the plan of the frame
        CHECK(calls[0].t1_step == frame_step);
    }
    CHECK(opens == 0 && publishes == 0);
    CHECK(same_order({"body"}));
    words_of_the_frame("off");
    CHECK(!update_per_tick::pass_active());
    // In the race too: with the switch off the lifted update runs once per frame.
    plan(2);
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 2);
    if (calls.size() == 2) CHECK(!calls[1].pass_active && calls[1].entry_ticks == 2);
    CHECK(opens == 0 && publishes == 0);
    CHECK(same_order({"body", "body"}));
}

// The load of a level (the briefing stall of build cand30, issue 333): the
// state of the game flow is Load, T1 is not paused and the plan holds ticks.
// The vehicles stand on the grid. The loop must not run there: the lifted
// update runs once with the time of the frame, and its Havok entry takes the
// plan.
void case_load() {
    setup();
    memory[flow_state] = load;
    plan(2);
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) {
        CHECK(calls[0].dt == 0.0667f);
        CHECK(!calls[0].pass_active && !calls[0].later_pass);
        CHECK(calls[0].entry_ticks == 2);
        CHECK(calls[0].t1_step == frame_step);
        CHECK(calls[0].word == frame_word);
    }
    CHECK(opens == 0 && publishes == 0);
    CHECK(same_order({"body"}));
    words_of_the_frame("load");
    CHECK(!update_per_tick::pass_active());
}

// The window of the race: the loop runs in the countdown and in the race
// only. Load, the state after the race and a construct without a flow
// manager keep the plain body.
void case_window() {
    auto ctx = context();
    const std::uint64_t states[] = {load, countdown, race, after_race};
    const bool expected[] = {false, true, true, false};
    for (unsigned i = 0; i < 4; ++i) {
        setup();
        memory[flow_state] = states[i];
        hooks = true;
        plan(1);
        frame(ctx, 0.0333f);
        CHECK(calls.size() == 1);
        if (calls.size() == 1) {
            CHECK(calls[0].pass_active == expected[i]);
            CHECK(!calls[0].later_pass);
            CHECK(calls[0].entry_ticks == 1);
        }
        const bool looped = expected[i];
        CHECK(opens == (looped ? 1u : 0u));
        CHECK(publishes == (looped ? 1u : 0u));
        CHECK(same_order(looped ? std::vector<std::string>{"open", "body", "publish"}
                                : std::vector<std::string>{"body"}));
        CHECK(!update_per_tick::pass_active());
    }
    // A construct without a flow manager: the plain body, whatever stands at
    // the address that a null manager would read.
    setup();
    memory[construct + 0x48u] = 0;
    memory[0x68u] = race;
    plan(1);
    frame(ctx, 0.0333f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) CHECK(!calls[0].pass_active);
    CHECK(opens == 0 && publishes == 0);
    CHECK(same_order({"body"}));
    CHECK(!update_per_tick::pass_active());
}

// The plan holds two ticks: two passes, each with the time of its tick.
void case_two() {
    setup();
    plan(2);
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 2);
    if (calls.size() == 2) {
        // The first pass gets firstSeconds.
        CHECK(calls[0].dt == first);
        CHECK(calls[0].pass_active && !calls[0].later_pass);
        CHECK(calls[0].entry_ticks == 1 && calls[0].entry_seconds == first);
        CHECK(calls[0].t1_step == 31000u);
        CHECK(calls[0].word == bits(static_cast<float>(31000.0 * 1e-6)));
        // The second pass gets tickSeconds.
        CHECK(calls[1].dt == tick);
        CHECK(calls[1].pass_active && calls[1].later_pass);
        CHECK(calls[1].entry_ticks == 1 && calls[1].entry_seconds == tick);
        CHECK(calls[1].t1_step == 33333u);
        CHECK(calls[1].word == bits(static_cast<float>(33333.0 * 1e-6)));
        // The second pass enters the lifted update with the construct, not
        // with the r3 that the first pass left.
        CHECK(calls[0].construct == construct);
        CHECK(calls[1].construct == construct);
    }
    CHECK(opens == 1);
    CHECK(publishes == 1 && published_ticks == 2);  // publication once, with the ticks of the frame
    // Hook order of the passes: open, [words, body] x 2, restore, publish.
    CHECK(same_order({"open", "body", "body", "publish"}));
    words_of_the_frame("two");  // the restore after the last pass
    CHECK(!update_per_tick::pass_active());
    CHECK(physics_clock::clock().previous.ticks == 0);
}

// The construct of each pass (builds cand30 and cand32, issue 333). The
// lifted update returns void and leaves the r3 of its last call. The second
// pass of the first frame of two ticks entered the lifted update with that
// r3, the Timer of the game flow manager, and the lifted HavokUpdate called
// NULL at lr 0x004F0CD4. Each pass enters with the construct, and the line
// counts the passes whose r3 was not the construct.
void case_argument() {
    setup();
    hooks = true;
    auto ctx = context();
    plan(3);
    frame(ctx, 0.1f);  // starts the second
    CHECK(calls.size() == 3);
    for (const auto& call : calls) CHECK(call.construct == construct);
    CHECK(opens == 1 && publishes == 1 && published_ticks == 3);
    now_us = 1000001;
    plan(2);
    frame(ctx, 0.0667f);  // one second passed: the line of the second
    CHECK(calls.size() == 5);
    for (unsigned i = 3; i < calls.size(); ++i) CHECK(calls[i].construct == construct);
    // The line of the second holds the passes of both frames and the argfix
    // of the passes after the first: 2 of the first frame and 1 of the second.
}

// A plan without a tick: no body call of the loop. The update of the game
// runs as before the switch.
void case_zero() {
    setup();
    plan(0);
    auto ctx = context();
    frame(ctx, 0.0f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) {
        CHECK(calls[0].dt == 0.0f);
        CHECK(!calls[0].pass_active);
        CHECK(calls[0].entry_ticks == 0);
    }
    CHECK(opens == 0 && publishes == 0);
    CHECK(same_order({"body"}));
    words_of_the_frame("zero");
    // The race runs and the frame has no tick: a frame between two ticks. The
    // next frame with a tick, a pause, a time rate of 0 and a state outside the
    // race are none.
    CHECK(update_per_tick::between_ticks());
    plan(1);
    frame(ctx, 0.0333f);
    CHECK(!update_per_tick::between_ticks());
    for (unsigned i = 0; i < 3; ++i) {
        setup();
        if (i == 0) memory[pause] = 1;
        if (i == 1) memory[mode + 0x14u] = 0;
        if (i == 2) memory[flow_state] = load;
        update_per_tick::set_between(true);
        plan(0);
        frame(ctx, 0.0f);
        CHECK(!update_per_tick::between_ticks());
    }
}

// A paused game: the plan goes back for the Havok entry.
void case_paused() {
    setup();
    plan(2);
    memory[pause] = 1;
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) {
        CHECK(calls[0].dt == 0.0667f);
        CHECK(!calls[0].pass_active);
        CHECK(calls[0].entry_ticks == 2);
    }
    CHECK(opens == 0 && publishes == 0);
    words_of_the_frame("paused");
}

// A time rate of 0: as a paused game.
void case_rate0() {
    setup();
    plan(2);
    memory[mode + 0x14u] = 0;
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 1);
    if (calls.size() == 1) {
        CHECK(calls[0].dt == 0.0667f);
        CHECK(calls[0].entry_ticks == 2);
    }
    CHECK(opens == 0 && publishes == 0);
    words_of_the_frame("rate0");
}

// No GlobalVars: the update of the game runs as before the switch.
void case_noglobals() {
    setup();
    memory[globals_cell] = 0;  // g_pGlobalVars is null
    plan(2);
    auto ctx = context();
    frame(ctx, 0.0667f);
    CHECK(calls.size() == 1);
    CHECK(opens == 0 && publishes == 0);
}

// The pad update of the frame writes both one-frame button flags.
void pad(bool reset, bool skip) {
    memory[globals + 0x1ECu] = reset;
    memory[globals + 0x1F4u] = skip;
}

// The presses that the ticks of a frame saw, one digit per pass.
std::string pressed(std::size_t from) {
    std::string result;
    for (std::size_t i = from; i < calls.size(); ++i) result += static_cast<char>('0' + calls[i].presses);
    return result;
}

// A press is a flag of one frame. A press on a frame between two ticks waits
// for the next tick, one tick sees one press, and a pause or the end of the
// race drops a press that waits.
void case_press() {
    auto ctx = context();
    const auto run = [&](unsigned ticks, bool reset, bool skip) {
        const std::size_t from = calls.size();
        pad(reset, skip);
        plan(ticks);
        frame(ctx, 0.0f);
        return pressed(from);
    };
    setup();
    CHECK(run(1, false, true) == "2");   // on a tick: as without the hold
    CHECK(run(1, false, false) == "0");
    run(0, false, true);                 // between two ticks
    run(0, false, false);
    CHECK(run(2, false, false) == "20");
    CHECK(run(1, false, false) == "0");  // given once
    run(0, true, false);
    CHECK(run(1, false, false) == "1");
    run(0, true, false);
    run(0, false, true);
    CHECK(run(1, false, false) == "3");
    CHECK(run(3, true, true) == "300");  // one press belongs to one tick
    for (unsigned i = 0; i < 2; ++i) {
        const std::uint32_t cell = i ? flow_state : pause;
        const std::uint64_t before = memory[cell];
        run(0, true, true);
        memory[cell] = i ? after_race : 1;
        run(i, false, false);
        memory[cell] = before;
        CHECK(run(1, false, false) == "0");
    }
    now_us = 1000001;
    run(1, false, false);  // the line of the second: the four presses that waited
}

// The line: one per second of host time, with the calls of the second.
void case_line() {
    setup();
    plan(2);
    hooks = true;
    auto ctx = context();
    frame(ctx, 0.0667f);  // starts the second
    now_us = 500000;
    plan(1);
    frame(ctx, 0.0667f);  // in the same second: no line
    now_us = 1000001;
    plan(1);
    frame(ctx, 0.0667f);  // one second passed: the line of the second
    now_us = 2000001;
    plan(2);
    frame(ctx, 0.0667f);  // the counters started again
}

// The line of the plain body: one per second of host time, from the fallback
// path too, with the state of the last call.
void case_fallline() {
    setup();
    memory[flow_state] = load;
    hooks = true;
    auto ctx = context();
    plan(2);
    frame(ctx, 0.0667f);  // starts the second
    now_us = 500000;
    plan(2);
    frame(ctx, 0.0667f);  // in the same second: no line
    now_us = 1000001;
    plan(2);
    frame(ctx, 0.0667f);  // one second passed: the line of the second
    now_us = 2000001;
    memory[pause] = 1;
    plan(3);
    frame(ctx, 0.0667f);  // a paused game: the line holds the pause byte
    memory[pause] = 0;
}

// The reader of the switch throws for a bad mode.
void case_on() { (void)update_per_tick::on(); }

void case_log() { (void)update_per_tick::logging(); }

} // namespace

// The stand-in of the memory of ppu_recomp.h.
std::uint8_t vm_read8(std::uint32_t address) { return static_cast<std::uint8_t>(memory[address]); }
std::uint32_t vm_read32(std::uint32_t address) { return static_cast<std::uint32_t>(memory[address]); }
std::uint64_t vm_read64(std::uint32_t address) { return memory[address]; }
void vm_write8(std::uint32_t address, std::uint8_t value) { memory[address] = value; }
void vm_write32(std::uint32_t address, std::uint32_t value) {
    memory[address] = (memory[address] & 0xFFFFFFFF00000000ull) | value;
}
void vm_write64(std::uint32_t address, std::uint64_t value) { memory[address] = value; }

namespace update_per_tick {

void vehicle_step_update_open() {
    ++opens;
    order.push_back("open");
}

void vehicle_step_update_publish(unsigned ticks) {
    ++publishes;
    published_ticks = ticks;
    order.push_back("publish");
}

std::uint64_t fixture_now_us() { return now_us; }
std::uint64_t fixture_thread() { return 7; }
std::FILE* fixture_out() { return stdout; }

} // namespace update_per_tick

// The lifted MotorStorm::Update 0x004EBD10: it reads the construct in r3 and
// dt in f1, and its Havok entry takes the plan of the pass. The body returns
// void and leaves the r3 of its last call: row 23 calls
// GAMEFLOWMANAGER::onMsgUpdate with the game flow manager, which returns with
// its Timer (manager + 0x30) in r3.
void game_original_motorstorm_update(ppu_context* ctx) {
    Call call{};
    call.construct = static_cast<std::uint32_t>(ctx->gpr[3]);
    call.dt = static_cast<float>(ctx->fpr[1]);
    call.pass_active = update_per_tick::pass_active();
    call.later_pass = update_per_tick::later_pass();
    call.t1_step = vm_read64(t1_step);
    call.word = vm_read32(words[0]);
    call.presses = vm_read8(globals + 0x1ECu) + 2u * vm_read8(globals + 0x1F4u);
    order.push_back("body");
    const auto entry = physics_clock::takePrevious();
    call.entry_ticks = entry.ticks;
    call.entry_seconds = entry.firstSeconds;
    calls.push_back(call);
    if (hooks) {
        // The wrappers of the systems of the body.
        update_per_tick::count(update_per_tick::havok);
        update_per_tick::count(update_per_tick::sync);
        update_per_tick::count(update_per_tick::character);
        update_per_tick::count(update_per_tick::camera);
        update_per_tick::count(update_per_tick::flow);
    }
    // The body reads its construct: its Havok entry reads the vtable word at
    // the tail of HavokUpdate 0x004F0BF0 (lr 0x004F0CD4). The Timer holds 0.
    CHECK(vm_read32(call.construct) == motorstorm_vtable);
    ctx->gpr[3] = flow_timer;
}

int main() {
    try {
        const char* name = std::getenv("UPT_CASE");
        const std::string selected = name ? name : "";
        if (selected == "off") case_off();
        else if (selected == "two") case_two();
        else if (selected == "argument") case_argument();
        else if (selected == "zero") case_zero();
        else if (selected == "paused") case_paused();
        else if (selected == "rate0") case_rate0();
        else if (selected == "noglobals") case_noglobals();
        else if (selected == "press") case_press();
        else if (selected == "line") case_line();
        else if (selected == "load") case_load();
        else if (selected == "window") case_window();
        else if (selected == "fallline") case_fallline();
        else if (selected == "on") case_on();
        else if (selected == "log") case_log();
        else std::printf("FAIL unknown case %s\n", selected.c_str());
    } catch (const std::exception& error) {
        std::printf("X message=%s\n", error.what());
        return 0;
    }
    if (problems) {
        std::printf("FAIL %u problems\n", problems);
        return 0;
    }
    std::printf("PASS\n");
    return 0;
}
