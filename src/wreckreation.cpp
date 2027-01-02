#include "wreckreation.h"

#include "choice_file.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace wreckreation {
namespace {

// The times of day of each track, in the order of the old online races, with the
// number of the name in the texts of the game. The online races left out the dark
// clouds of Rockhopper, which only the festival has. The words are those of the file.
struct Time { const char* sky; unsigned text; };
struct Track { const char* name; unsigned text, classes; Time times[7]; };
const Track kTracks[] = {
    {"grizzly", 1529, 0x7F, {{"3Dsky_grizzly_morning_clouds", 1517}, {"3Dsky_grizzly_midday_clear", 1518}, {"3Dsky_grizzly_midday_clouds", 1523},
                             {"3Dsky_grizzly_mist", 1524}, {"3Dsky_grizzly_dusk_clouds", 1526}, {"3Dsky_grizzly_sunset", 1520}}},
    {"coyoterage", 1528, 0x7F, {{"3Dsky_coyote_morning_clouds", 1517}, {"3Dsky_coyote_midday_clear", 1518}, {"3Dsky_coyote_afternoon_clouds2", 1519},
                                {"3Dsky_coyote_evening_clouds", 1527}, {"3Dsky_coyote_dusk_clouds", 1526}, {"3Dsky_coyote_night", 1521}}},
    {"mudpool", 1533, 0x67, {{"3Dsky_mudpool_morning_clouds", 1517}, {"3Dsky_mudpool_overcast", 1522}, {"3Dsky_mudpool_clear", 1525},
                             {"3Dsky_mudpool_dusk_clouds", 1526}}},
    {"rockhopper", 1534, 0x17, {{"3Dsky_rockhopper_morning_clouds", 1517}, {"3Dsky_rockhopper_dark_clouds", 1523},
                                {"3Dsky_rockhopper_dusk_clouds", 1526}, {"3Dsky_rockhopper_sunset", 1520}}},
    {"tenderiser", 1532, 0x37, {{"3Dsky_tenderizer_morning_clouds", 1517}, {"3Dsky_tenderizer_overcast", 1522},
                                {"3Dsky_tenderizer_dark_clouds", 1523}, {"3Dsky_tenderizer_mist", 1524}}},
    {"dustdevil", 1535, 0x7F, {{"3Dsky_dustdevil_midday_clouds", 1518}, {"3Dsky_dustdevil_scorcher", 1519}, {"3Dsky_dustdevil_sunset_clear", 1520},
                               {"3Dsky_dustdevil_night", 1521}}},
    {"sidewindergulch", 1531, 0x7D, {{"3Dsky_sidewinder_morning1", 1517}, {"3Dsky_sidewinder_midday_clear", 1518},
                                     {"3Dsky_sidewinder_afternoon", 1519}, {"3Dsky_sidewinder_sunset", 1520}}},
    {"raingodmesa", 1530, 0x1D, {{"3Dsky_raingod_cumulus", 1523}, {"3Dsky_raingod_TGS", 1519}, {"3Dsky_raingod_eveningclouds", 1527},
                                 {"3Dsky_raingod_sunset", 1520}, {"3Dsky_raingod_duskclouds", 1526}}},
};
constexpr int kTrackCount = static_cast<int>(sizeof kTracks / sizeof *kTracks);
const struct { unsigned text; const char* word; } kTimeWords[] = {
    {1517, "morning"}, {1518, "midday"}, {1519, "afternoon"}, {1520, "sunset"}, {1521, "night"}, {1522, "overcast"},
    {1523, "clouds"}, {1524, "mist"}, {1525, "clear"}, {1526, "dusk"}, {1527, "evening"}};
const char* const kClassNames[kClasses] = {"bike", "atv", "buggy", "rallycar", "racetruck", "mudplugger", "bigrig"};
constexpr unsigned kAllClasses = (1u << kClasses) - 1u;

// The wishes stay as they are when a track does not know them: the next one may.
struct {
    int track = 1;          // coyoterage
    unsigned time = 1517;
    int laps = 3;
    unsigned classes = kAllClasses;
    int least = 11, most = 14;
    bool catch_up = true;
    std::string vehicle;
    std::uint64_t seed = 0; // 0: another draw in each race
} wish;
std::string file;
std::uint64_t random_state;

int time_index() {
    const Time* const times = kTracks[wish.track].times;
    for (int i = 0; times[i].sky; ++i) if (times[i].text == wish.time) return i;
    return 0;
}
int time_count() {
    int count = 0;
    while (kTracks[wish.track].times[count].sky) ++count;
    return count;
}
unsigned classes() {
    const unsigned both = wish.classes & kTracks[wish.track].classes;
    return both ? both : kTracks[wish.track].classes;
}

// splitmix64 by Sebastiano Vigna (public domain). The random numbers of the game stay untouched.
std::uint64_t next_random() {
    std::uint64_t z = random_state += 0x9E3779B97F4A7C15u;
    z = (z ^ z >> 30) * 0xBF58476D1CE4E5B9u;
    z = (z ^ z >> 27) * 0x94D049BB133111EBu;
    return z ^ z >> 31;
}
int below(std::size_t end) { return static_cast<int>(next_random() % end); }

bool number(const char* text, int first, int last, int& out) {
    char* end = nullptr;
    const long value = std::strtol(text, &end, 10);
    if (end == text || *end || value < first || value > last) return false;
    out = static_cast<int>(value);
    return true;
}
bool read_classes(const char* text) {
    unsigned mask = 0;
    while (*text) {
        const std::size_t length = std::strcspn(text, ",");
        int found = -1;
        for (int i = 0; i < kClasses; ++i)
            if (std::strlen(kClassNames[i]) == length && !std::strncmp(kClassNames[i], text, length)) found = i;
        if (found < 0) return false;
        mask |= 1u << found;
        text += length + (text[length] == ',');
    }
    if (mask) wish.classes = mask;
    return mask != 0;
}
bool read(const char* key, const char* value) {
    int n = 0;
    if (!std::strcmp(key, "track")) {
        for (int i = 0; i < kTrackCount; ++i) if (!std::strcmp(kTracks[i].name, value)) { wish.track = i; return true; }
        return false;
    }
    if (!std::strcmp(key, "time")) {
        for (const auto& t : kTimeWords) if (!std::strcmp(t.word, value)) { wish.time = t.text; return true; }
        return false;
    }
    if (!std::strcmp(key, "laps")) return number(value, 1, kMostLaps, wish.laps);
    if (!std::strcmp(key, "classes")) return read_classes(value);
    if (!std::strcmp(key, "rivals_min")) return number(value, 1, kMostRivals, wish.least);
    if (!std::strcmp(key, "rivals_max")) return number(value, 1, kMostRivals, wish.most);
    if (!std::strcmp(key, "catch_up")) { if (!number(value, 0, 1, n)) return false; wish.catch_up = n; return true; }
    if (!std::strcmp(key, "vehicle")) { if (*value && class_of(value) < 0) return false; wish.vehicle = value; return true; }
    if (!std::strcmp(key, "seed")) { if (!number(value, 0, 1000000000, n)) return false; wish.seed = static_cast<unsigned>(n); return true; }
    return false;
}
void read_file() {
    std::FILE* in = std::fopen(file.c_str(), "rb");
    if (!in) return;   // the first start
    std::string line;
    while (choice_file::next_line(in, line)) {
        const std::size_t sign = line.find('=');
        if (sign == std::string::npos) continue;
        if (!read(line.substr(0, sign).c_str(), line.c_str() + sign + 1))
            std::fprintf(stderr, "[wreck] %s: %s is not a choice\n", file.c_str(), line.c_str());
    }
    std::fclose(in);
    if (wish.least > wish.most) wish.least = wish.most;
}
void write_file() {
    std::string text = std::string("track=") + kTracks[wish.track].name + "\ntime=";
    for (const auto& t : kTimeWords) if (t.text == wish.time) text += t.word;
    text += "\nlaps=" + std::to_string(wish.laps) + "\nclasses=";
    for (int i = 0, n = 0; i < kClasses; ++i) if (wish.classes >> i & 1) text += (n++ ? "," : "") + std::string(kClassNames[i]);
    text += "\nrivals_min=" + std::to_string(wish.least) + "\nrivals_max=" + std::to_string(wish.most) +
            "\ncatch_up=" + (wish.catch_up ? "1" : "0") + "\nvehicle=" + wish.vehicle + "\n";
    if (wish.seed) text += "seed=" + std::to_string(wish.seed) + "\n";
    const std::string fresh = file + ".new";
    std::FILE* out = std::fopen(fresh.c_str(), "wb");
    bool good = out && std::fwrite(text.data(), 1, text.size(), out) == text.size();
    if (out) good = std::fclose(out) == 0 && good;
    if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;
    std::remove(fresh.c_str());
    std::fprintf(stderr, "[wreck] cannot write %s; the choices hold for this run\n", file.c_str());
}

// One step in a list of `count` values.
bool step_in(int& index, int count, int step, bool around) {
    const int to = index + step;
    if (!around && (to < 0 || to >= count)) return false;
    index = (to + count) % count;
    return true;
}
// The rest of a vehicle behind its class: two digits for the body, two for the paint.
bool numbered(const char* text) {
    for (const char* form = "00_LV00"; *form; ++form, ++text)
        if (*form == '0' ? *text < '0' || *text > '9' : *text != *form) return false;
    return !*text;
}
std::string body(const std::string& vehicle) { return vehicle.substr(0, vehicle.find('_')); }

}  // namespace

bool enabled() { return !file.empty(); }

void load() {
    const char* const path = std::getenv("MS_WRECKREATION");
    file = path ? path : "";
    if (!enabled()) return;
    read_file();
    random_state = wish.seed ? wish.seed : static_cast<std::uint64_t>(std::chrono::system_clock::now().time_since_epoch().count());
    const Choice c = choice();
    std::fprintf(stderr, "[wreck] track %d %s, %d laps, classes %02X, %d to %d rivals, catch-up %s, vehicle %s\n",
                 c.track, c.sky, c.laps, c.classes, c.least, c.most, c.catch_up ? "on" : "off", c.vehicle.empty() ? "none" : c.vehicle.c_str());
}

Choice choice() {
    const Track& track = kTracks[wish.track];
    const Time& time = track.times[time_index()];
    return {wish.track, time.sky, track.text, time.text, wish.laps, classes(), wish.least, wish.most, wish.catch_up, wish.vehicle};
}

bool catch_up() { return !enabled() || wish.catch_up; }

bool change(Option option, int step, bool around) {
    int index = 0;
    switch (option) {
    case kTrack:
        if (!step_in(wish.track, kTrackCount, step, around)) return false;
        break;
    case kTime:
        index = time_index();
        if (!step_in(index, time_count(), step, around)) return false;
        wish.time = kTracks[wish.track].times[index].text;
        break;
    case kLaps:
        index = wish.laps - 1;
        if (!step_in(index, kMostLaps, step, around)) return false;
        wish.laps = index + 1;
        break;
    case kLeast:
        index = wish.least - 1;
        if (!step_in(index, kMostRivals, step, around)) return false;
        wish.least = index + 1;
        wish.most = std::max(wish.most, wish.least);
        break;
    case kMost:
        index = wish.most - 1;
        if (!step_in(index, kMostRivals, step, around)) return false;
        wish.most = index + 1;
        wish.least = std::min(wish.least, wish.most);
        break;
    case kCatchUp:   // on or off: each step gives the other one
        wish.catch_up = !wish.catch_up;
        break;
    default:
        return false;
    }
    write_file();
    return true;
}

bool known(int number) { return number >= 0 && number < kClasses && kTracks[wish.track].classes >> number & 1; }

bool toggle(int number) {
    if (!known(number)) return false;
    // The classes that the track does not know keep their wish.
    const unsigned now = classes(), bit = 1u << number;
    if (now == bit) return false;
    wish.classes = (wish.classes & ~kTracks[wish.track].classes) | (now ^ bit);
    write_file();
    return true;
}

void choose_vehicle(const std::string& vehicle) {
    if (vehicle == wish.vehicle || class_of(vehicle) < 0) return;
    wish.vehicle = vehicle;
    write_file();
}
bool vehicle_fits() {
    const int number = class_of(wish.vehicle);
    return number >= 0 && classes() >> number & 1;
}

int class_of(const std::string& vehicle) {
    for (int i = 0; i < kClasses; ++i) {
        const std::size_t length = std::strlen(kClassNames[i]);
        if (!vehicle.compare(0, length, kClassNames[i]) && numbered(vehicle.c_str() + length)) return i;
    }
    return -1;
}

std::vector<std::string> draw(const std::vector<std::string>& pool) {
    std::vector<std::string> all;
    for (const std::string& vehicle : pool) {
        const int number = class_of(vehicle);
        if (number < 0 || !(classes() >> number & 1) || vehicle == wish.vehicle) continue;   // also "none" and "player"
        if (std::find(all.begin(), all.end(), vehicle) == all.end()) all.push_back(vehicle);
    }
    for (std::size_t i = all.size(); i > 1; --i) std::swap(all[i - 1], all[below(i)]);
    const std::size_t count = static_cast<std::size_t>(wish.least + below(wish.most - wish.least + 1));
    std::vector<std::string> rivals, bodies{body(wish.vehicle)};   // the game loads the one of the player too
    for (const std::string& vehicle : all) {
        if (rivals.size() == count) break;
        const bool there = std::find(bodies.begin(), bodies.end(), body(vehicle)) != bodies.end();
        if (!there && static_cast<int>(bodies.size()) == kMostBodies) continue;
        if (!there) bodies.push_back(body(vehicle));
        rivals.push_back(vehicle);
    }
    return rivals;
}

}  // namespace wreckreation
