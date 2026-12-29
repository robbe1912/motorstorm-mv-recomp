// Fixture of scripts/check_camera_follow.py: a vehicle that weaves for 4 s, 120 frames of the console,
// with the two springs of the chase camera behind it, and then the view from a bike.
#include "ppu_recomp.h"
#include <iostream>
#include <stdexcept>

void motorstorm_vehicle_camera(ppu_context*);
void motorstorm_fixed_camera(ppu_context*);

using race::get;
using race::put;
constexpr std::uint32_t kOffset = 0x10139A00, kPlace = 0x101399F0, kValid = 0x10139A10, kView = 0x10139A14;
constexpr std::uint32_t kRealStep = race::kGlobals + 0xA0;
static const std::map<std::uint32_t, double> numbers = {   // in the data of the game
    {0x10007170, 1.0 / 60}, {0x10007174, 1.0 / 60}, {0x10007178, 1.0 / 60}, {0x1000717C, 1.0 / 60}, {0x10007180, 60}, {0x10007184, 60}, {0x10007188, 60},
    {0x1000718C, 60}, {0x100622D4, 0.1}, {0x100622D8, 1.0}, {0x100622DC, 0.2}, {0x100622E0, 0.1}, {0x101398C0, 0.05}, {0x10139898, 0.05}};

// UpdateFinalChaseCamera on one axis, and the numbers that count per call.
struct Chase {
    double road = 0, speed = 0;                      // the vehicle
    double x = 0, v = 0, look = 0, x2 = 0, v2 = 0;   // the springs, and the place that the camera looks at
    double way = 0, filter = 1, bonnet = 1, target = 1, crash = 1;
    unsigned calls = 0, activate = 5;
};
static Chase chase;
struct GuestJump {};
static bool jump = false;
static double vehicle_step = 0;
void game_original_vehicle_camera(ppu_context* context) {
    vehicle_step = get(0x10007170);
    if (jump) throw GuestJump{};
    chase.v += (900.0 * (chase.road - chase.x) + 80.0 * (chase.speed - chase.v)) * get(0x10007170);
    chase.x += chase.v * get(0x10007174);
    const double moved = (chase.x - chase.look) * get(0x10007180);
    chase.look = chase.x;
    chase.v2 += (20.0 * (chase.look - chase.x2) + 8.0 * (moved - chase.v2)) * get(0x10007178);
    chase.x2 += chase.v2 * get(0x1000717C);
    chase.way += get(0x100622D4) + get(0x100622D8);
    chase.filter *= 1.0 - get(0x101398C0);
    chase.bonnet *= 1.0 - get(0x10139898);
    chase.target *= 1.0 - get(0x100622DC);
    chase.crash *= 1.0 - get(0x100622E0);
    if (++chase.calls == chase.activate) motorstorm_fixed_camera(context);   // the game activates a camera inside of an update
}

// UpdateFixedCamera: the view from a bike. `bike` is its place.
static double bike = 0, fixed_step = 0;
static bool on_bike = false;
static std::uint32_t view = 0;   // another number: a look back
void game_original_fixed_camera(ppu_context*) {
    fixed_step = get(0x10007170);
    if (jump) throw GuestJump{};
    if (race::word(kView) != view) {
        race::word(kView) = view;
        race::word(kValid) = 0;
        for (std::uint32_t i = 0; i < 12; i += 4) put(kOffset + i, 0);
    }
    if (view || !on_bike) return;
    for (std::uint32_t i = 0; i < 12; i += 4) {
        const double offset = get(kOffset + i), place = (1 + i) * bike + offset;
        put(kOffset + i, 0.3 * (offset + (race::word(kValid) ? place - get(kPlace + i) : 0.0)));
        put(kPlace + i, place);
    }
    race::word(kValid) = 0x01000000;
}

static void begin(double pace) {
    race::begin(pace);
    for (const auto& [address, value] : numbers) put(address, value);
    put(0x1006225C, 0.3);
    race::word(kView) = race::word(kValid) = view = 0;
    for (std::uint32_t i = 0; i < 12; i += 4) race::word(kOffset + i) = race::word(kPlace + i) = 0;
    chase = {};
    on_bike = false;
    bike = 0;
}
static bool kept() {
    for (const auto& [address, value] : numbers) {
        const float original = static_cast<float>(value);
        if (std::memcmp(&race::word(address), &original, sizeof original)) return false;
    }
    return true;
}
// 4 s and 3 s that hold a whole number of steps at 30 frames per second: 33333 us, or 8333 us in slow motion.
static double whole(double seconds, double pace) { return seconds * (pace == 1.0 ? 0.99999 : 0.99996); }
static void call(void (*camera)(ppu_context*)) {
    ppu_context context{};
    camera(&context);
}

static void check_jump(void (*camera)(ppu_context*), const double& step) {
    begin(1.0);
    race::step(16667);
    jump = true;
    bool caught = false;
    try {
        call(camera);
    } catch (const GuestJump&) {
        caught = true;
    }
    jump = false;
    CHECK(caught && near(step, 0.016667 / 2));
    CHECK(kept());
    race::step(10000);
    call(camera);
    CHECK(near(step, 0.005));
    CHECK(kept());
}

// The distance to the vehicle at each tenth of a second.
static std::vector<double> weave(const std::string& rate, double pace) {
    begin(pace);
    std::vector<double> gaps;
    double time = 0;
    race::run(rate, whole(4.0, pace), pace, [&](unsigned) {
        const double wall = race::word(race::kGlobals + 0x64) * 1e-6 / pace, before = chase.x2 - chase.road;
        time += wall;
        const double road = 1.5 * std::sin(2.0 * time);
        chase.speed = (road - chase.road) / wall;
        chase.road = road;
        call(motorstorm_vehicle_camera);
        for (double at; (at = 0.1 * static_cast<double>(gaps.size() + 1)) <= time + 1e-9 && at < 3.95;)
            gaps.push_back(before + (chase.x2 - chase.road - before) * (1.0 - (time - at) / wall));
    });
    return gaps;
}
// The offset of the eye: 1.5 s at 30 m/s, 0.2 s of braking, then 5 m/s.
static std::vector<double> ride(const std::string& rate, double pace) {
    begin(pace);
    on_bike = true;
    std::vector<double> offsets;
    double time = 0, last = 0;
    race::run(rate, whole(3.0, pace), pace, [&](unsigned) {
        const double wall = race::word(race::kGlobals + 0x64) * 1e-6 / pace, middle = time + wall / 2;
        time += wall;
        bike += pace * wall * (middle < 1.5 ? 30.0 : middle < 1.7 ? 30.0 - 125.0 * (middle - 1.5) : 5.0);
        call(motorstorm_fixed_camera);
        for (double at; (at = 0.1 * static_cast<double>(offsets.size() + 1)) <= time + 1e-9 && at < 2.95;)
            offsets.push_back(last + (get(kOffset) - last) * (1.0 - (time - at) / wall));
        last = get(kOffset);
    });
    return offsets;
}
static double apart(const std::vector<double>& a, const std::vector<double>& b) {
    double most = a.size() == b.size() && !a.empty() ? 0 : 1e9;
    for (std::size_t i = 0; i < std::min(a.size(), b.size()); ++i) {
        const bool finite_sample = std::isfinite(a[i]) && std::isfinite(b[i]);
        CHECK(finite_sample);
        if (!finite_sample) return most;
        most = std::max(most, std::fabs(a[i] - b[i]));
    }
    return most;
}

static void log_steps() {
    begin(1.0);
    chase.activate = 0;
    race::word(kRealStep + 4) = 16667;
    for (const unsigned us : {50000u, 33334u, 33333u, 33301u, 0u}) {
        race::step(us);
        call(motorstorm_vehicle_camera);
        call(motorstorm_fixed_camera);
    }
    race::step(10000);
    jump = true;
    try {
        call(motorstorm_vehicle_camera);
    } catch (const GuestJump&) {
        jump = false;
    }
    CHECK(!jump && kept());

    begin(1.0);
    chase.activate = 1;   // Only the outer vehicle call counts.
    race::step(33299);
    call(motorstorm_vehicle_camera);
    CHECK(kept());
    race::step(16667);
    call(motorstorm_fixed_camera);
    CHECK(kept());
    for (unsigned i = 1; i <= 256 * 30; ++i) {
        race::step(i < 30 ? 16667 : 10000);
        call(motorstorm_vehicle_camera);
    }
}

static void exercise(char** argv) {
    const std::string rate = argv[1];
    const bool on = !std::strcmp(argv[2], "on"), fast = rate != "30" && rate != "20" && rate != "15";
    const std::vector<double> console = weave("30", 1.0);
    const Chase wanted = chase;
    for (const double pace : {1.0, 0.25}) {
        const double gap = apart(weave(rate, pace), console);
        CHECK(kept());
        if (!fast) {                                   // the camera of the game, call by call
            const Chase seen = chase;
            const unsigned calls = rate == "30" ? 120 : rate == "20" ? 80 : 60;
            CHECK(seen.calls == calls && near(seen.way, 1.1 * calls, 1e-5) && fixed_step == static_cast<float>(1.0 / 60));
            CHECK(rate != "30" || gap < (pace == 1.0 ? 1e-9 : 1e-4));
            if (calls < 120 && on) {
                std::cout << rate << ' ' << pace << ' ' << gap << '\n';
                CHECK(near(gap, calls == 60 ? 1.088 : 0.654, 0.0005));
            }
        } else if (on) {
            CHECK(gap < 0.25);
            CHECK(near(chase.way, wanted.way));
            CHECK(near(std::log(chase.filter), std::log(wanted.filter)) && near(std::log(chase.bonnet), std::log(wanted.bonnet)));
            CHECK(near(std::log(chase.target), std::log(wanted.target)) && near(std::log(chase.crash), std::log(wanted.crash)));
            // The camera that the fifth update activates gets the numbers of that update once.
            CHECK(near(fixed_step, std::min(race::frame(rate, 4) / 2, 1.0 / 60), 1e-3));
        } else {
            CHECK(gap > (rate == "60" ? 0.4 : 0.6) && chase.way > 1.5 * wanted.way && fixed_step == static_cast<float>(1.0 / 60));
        }
        // The view from a bike: 3 / 7 of the way per frame of the console.
        const std::vector<double> eye_wanted = ride("30", pace), eye = ride(rate, pace);
        const double eye_gap = apart(eye, eye_wanted);
        CHECK(near(eye_wanted[13], pace * 3.0 / 7.0, 0.01));
        if (on && fast) {
            CHECK(eye_gap < (rate == "uneven" ? 0.1 : 0.06) && near(eye[13], pace * 3.0 / 7.0, 0.01));
            CHECK(near(get(kOffset + 4) / get(kOffset), 5, 0.05) && near(get(kOffset + 8) / get(kOffset), 9, 0.05));
        } else {
            CHECK(fast ? eye[13] < 0.6 * eye_wanted[13] : eye[13] > 0.99 * eye_wanted[13]);
        }
        // A look back and the way back start the offset anew.
        race::step(static_cast<std::uint64_t>(1e6 * pace * race::frame(rate, 0) + 0.5));
        for (const std::uint32_t other : {1u, 1u, 0u}) {
            view = other;
            call(motorstorm_fixed_camera);
            CHECK(get(kOffset) == 0);
        }
        // The first call has no place before it. A view that is not from the bike leaves the offset.
        race::word(kValid) = 0;
        put(kOffset, 1);
        call(motorstorm_fixed_camera);
        CHECK(near(get(kOffset), on ? std::pow(0.3, std::min(1.0, 30 * race::frame(rate, 0))) : 0.3));
        on_bike = false;
        put(kOffset, 1);
        call(motorstorm_fixed_camera);
        CHECK(get(kOffset) == 1);
    }
    // A pause: the real-time timer moves the camera. A stall is one step, and no time is one, too.
    begin(1.0);
    race::step(0);
    for (const double real : {race::frame(rate, 0), 1.0, 0.0}) {
        race::word(kRealStep + 4) = static_cast<std::uint32_t>(1e6 * real + 0.5);
        call(motorstorm_fixed_camera);
        CHECK(near(fixed_step, on && real > 0 ? std::min(real / 2, 1.0 / 60) : 1.0 / 60, 2e-4));
    }
    // Before the game has its global variables.
    race::word(0x10138E40) = 0;
    call(motorstorm_fixed_camera);
    CHECK(fixed_step == static_cast<float>(1.0 / 60) && kept());
    if (on) {
        check_jump(motorstorm_vehicle_camera, vehicle_step);
        check_jump(motorstorm_fixed_camera, fixed_step);
    } else {
        // A nested camera off the bike needs no eye data. A read would insert the missing word.
        begin(1.0);
        race::words.erase(kOffset / 4);
        chase.activate = 1;
        call(motorstorm_vehicle_camera);
        CHECK(race::words.count(kOffset / 4) == 0);
    }
}

int main(int argc, char** argv) {
    if (argc == 4) {
        bool rejected = false;
        try {
            call(motorstorm_vehicle_camera);
        } catch (const std::runtime_error& error) {
            rejected = std::strcmp(error.what(), argv[3]) == 0;
        }
        CHECK(rejected);
    } else if (argc == 3) {
        exercise(argv);
    } else if (argc == 2 && !std::strcmp(argv[1], "log")) {
        log_steps();
    } else {
        return 2;
    }
    if (race::bad) return 1;
    std::puts("camera follow: passed");
    return 0;
}
