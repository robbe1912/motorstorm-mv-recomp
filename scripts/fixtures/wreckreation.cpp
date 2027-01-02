// The options of WRECKREATION for scripts/check_wreckreation.py: argv[1] names the state, argv[2] the file of the choices.
#include "wreckreation.h"

#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <set>
#include <sstream>
#include <string>
#include <vector>

using namespace wreckreation;

namespace {
#define CHECK(x) do { if (!(x)) { std::printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)

std::string content(const char* path) {
    std::ifstream in(path, std::ios::binary);
    std::ostringstream out;
    out << in.rdbuf();
    return out.str();
}
bool same(const Choice& c, int track, const char* sky, int laps, unsigned classes, int least, int most, bool catch_up) {
    return c.track == track && !std::strcmp(c.sky, sky) && c.laps == laps && c.classes == classes && c.least == least && c.most == most &&
           c.catch_up == catch_up;
}
// The classes that the old online races allowed on each track, and how many times of day there are.
const unsigned kMasks[] = {0x7F, 0x7F, 0x67, 0x17, 0x37, 0x7F, 0x7D, 0x1D};
const int kTimes[] = {6, 6, 4, 4, 4, 4, 4, 5};
const char* const kSkies[] = {"3Dsky_grizzly_", "3Dsky_coyote_", "3Dsky_mudpool_", "3Dsky_rockhopper_", "3Dsky_tenderizer_", "3Dsky_dustdevil_",
                              "3Dsky_sidewinder_", "3Dsky_raingod_"};
const char* const kNames[] = {"bike", "atv", "buggy", "rallycar", "racetruck", "mudplugger", "bigrig"};

void go(int track) { while (choice().track != track) change(kTrack, 1, true); }

int first(const char* path) {
    CHECK(same(choice(), 1, "3Dsky_coyote_morning_clouds", 3, 0x7F, 11, 14, true) && choice().vehicle.empty() && !vehicle_fits());
    CHECK(choice().track_text == 1528 && choice().sky_text == 1517);
    CHECK(content(path).empty());                             // nothing is written before a choice
    // The tracks: up and down stop at the ends, accept goes around.
    CHECK(change(kTrack, -1, false) && choice().track == 0 && !change(kTrack, -1, false) && choice().track == 0);
    CHECK(change(kTrack, -1, true) && choice().track == 7 && !change(kTrack, 1, false) && change(kTrack, 1, true) && choice().track == 0);
    std::set<std::string> skies;
    std::set<unsigned> names;
    for (int track = 0; track < 8; ++track) {
        go(track);
        CHECK(choice().classes == kMasks[track]);
        for (int i = 0; i < kClasses; ++i) CHECK(known(i) == bool(kMasks[track] >> i & 1));
        CHECK(!known(-1) && !known(kClasses));
        names.insert(choice().track_text);
        while (change(kTime, -1, false)) {}
        int count = 1;
        std::set<unsigned> texts{choice().sky_text};
        skies.insert(choice().sky);
        while (change(kTime, 1, false)) { ++count; texts.insert(choice().sky_text); skies.insert(choice().sky); }
        CHECK(count == kTimes[track] && static_cast<int>(texts.size()) == count);
        CHECK(!std::strncmp(choice().sky, kSkies[track], std::strlen(kSkies[track])));
        const std::string last = choice().sky;
        CHECK(change(kTime, 1, true) && last != choice().sky && change(kTime, -1, true) && last == choice().sky);
    }
    CHECK(skies.size() == 37 && names.size() == 8);
    // The time of day is a wish: a track without it shows its first one, and the next track has it again.
    go(1);
    while (choice().sky_text != 1526) change(kTime, 1, true);
    CHECK(!std::strcmp(choice().sky, "3Dsky_coyote_dusk_clouds"));
    go(5);
    CHECK(!std::strcmp(choice().sky, "3Dsky_dustdevil_midday_clouds"));
    go(7);
    CHECK(!std::strcmp(choice().sky, "3Dsky_raingod_duskclouds"));
    // Laps.
    go(1);
    CHECK(change(kLaps, 1, false) && change(kLaps, 1, false) && choice().laps == 5 && !change(kLaps, 1, false) && change(kLaps, 1, true) && choice().laps == 1);
    CHECK(!change(kLaps, -1, false));
    // The rivals: the minimum lifts the maximum, and the maximum lowers the minimum.
    for (int i = 0; i < 6; ++i) CHECK(change(kMost, -1, false));
    CHECK(choice().least == 8 && choice().most == 8 && change(kMost, 1, false) && choice().least == 8 && choice().most == 9);
    CHECK(change(kLeast, 1, false) && change(kLeast, 1, false) && choice().least == 10 && choice().most == 10);
    while (change(kLeast, 1, false)) {}
    CHECK(choice().least == 14 && choice().most == 14 && change(kLeast, 1, true) && choice().least == 1 && choice().most == 14);
    while (change(kMost, -1, false)) {}
    CHECK(choice().least == 1 && choice().most == 1 && change(kMost, -1, true) && choice().most == 14 && choice().least == 1);
    // Catch-up.
    CHECK(change(kCatchUp, 1, false) && !choice().catch_up && change(kCatchUp, 1, false) && choice().catch_up);
    CHECK(change(kCatchUp, -1, false) && !choice().catch_up && change(kCatchUp, -1, false) && choice().catch_up && change(kCatchUp, -1, false));
    CHECK(change(kCatchUp, 1, true) && choice().catch_up && change(kCatchUp, 1, true) && !choice().catch_up);
    CHECK(!change(kOptions, 1, true));
    CHECK(content(path) == "track=coyoterage\ntime=dusk\nlaps=1\nclasses=bike,atv,buggy,rallycar,racetruck,mudplugger,bigrig\n"
                           "rivals_min=1\nrivals_max=14\ncatch_up=0\nvehicle=\n");
    return 0;
}

int classes(const char* path) {
    go(2);                                                    // the mudpool knows no rally cars and no racing trucks
    CHECK(!toggle(3) && !toggle(7) && !toggle(-1) && choice().classes == 0x67);
    for (int i : {0, 1, 2, 5}) CHECK(toggle(i));
    CHECK(choice().classes == 0x40 && !toggle(6) && choice().classes == 0x40);
    CHECK(toggle(0) && toggle(6) && choice().classes == 0x01);
    go(1);                                                    // the two classes that the mudpool did not know are still allowed
    CHECK(choice().classes == 0x19);
    CHECK(content(path).find("classes=bike,rallycar,racetruck\n") != std::string::npos);
    CHECK(toggle(0) && toggle(4) && choice().classes == 0x08);
    go(2);                                                    // only rally cars: here that would be nobody, so everybody
    CHECK(choice().classes == 0x67);
    go(1);
    CHECK(choice().classes == 0x08);
    go(2);
    CHECK(toggle(1) && choice().classes == 0x65);             // one less than what the page shows
    go(1);
    CHECK(choice().classes == 0x6D);
    // The vehicle of the player has to fit too.
    CHECK(class_of("bike03_LV08") == 0 && class_of("mudplugger01_LV01") == 5 && class_of("bigrig05_LV02") == 6);
    CHECK(class_of("none") == -1 && class_of("player") == -1 && class_of("") == -1 && class_of("bike") == -1 && class_of("bikes01") == -1);
    for (const char* name : {"bike0bad", "bike03", "bike03_LV", "bike03_LV0", "bike03_LV08x", "bike3_LV08", "bike03_lv08", "bike003_LV08", "xbike03_LV08"})
        CHECK(class_of(name) == -1);
    choose_vehicle("atv02_LV03");
    CHECK(choice().vehicle == "atv02_LV03" && !vehicle_fits() && toggle(1) && vehicle_fits());
    choose_vehicle("none");
    CHECK(choice().vehicle == "atv02_LV03" && content(path).find("vehicle=atv02_LV03\n") != std::string::npos);
    go(6);                                                    // no ATVs in Sidewinder Gulch
    CHECK(!vehicle_fits());
    return 0;
}

std::vector<std::string> pool(int bodies, int liveries) {
    std::vector<std::string> all{"none", "player"};
    for (int twice = 0; twice < 2; ++twice)
        for (const char* name : kNames)
            for (int body = 1; body <= bodies; ++body)
                for (int livery = 1; livery <= liveries; ++livery) {
                    char id[32];
                    std::snprintf(id, sizeof id, "%s%02d_LV%02d", name, body, livery);
                    all.push_back(id);
                }
    return all;
}
int check_draw(const std::vector<std::string>& rivals, int least, int most, unsigned mask) {
    CHECK(static_cast<int>(rivals.size()) >= least && static_cast<int>(rivals.size()) <= most);
    std::set<std::string> ids, bodies{choice().vehicle.substr(0, choice().vehicle.find('_'))};   // of the whole grid, with the player
    for (const std::string& r : rivals) {
        CHECK(class_of(r) >= 0 && mask >> class_of(r) & 1 && r != choice().vehicle);
        ids.insert(r);
        bodies.insert(r.substr(0, r.find('_')));
    }
    CHECK(ids.size() == rivals.size() && static_cast<int>(bodies.size()) <= kMostBodies);
    return 0;
}
int rivals(const char*) {
    choose_vehicle("bike01_LV01");
    while (change(kLeast, -1, false)) {}
    while (change(kMost, 1, false)) {}
    std::vector<int> counts(kMostRivals + 1);
    std::set<std::string> seen, orders;
    int most_bodies = 0;
    for (int i = 0; i < 4000; ++i) {
        const std::vector<std::string> r = draw(pool(5, 5));
        if (check_draw(r, 1, 14, 0x7F)) return 1;
        ++counts[r.size()];
        std::string order;
        std::set<std::string> bodies{"bike01"};
        for (const std::string& id : r) { seen.insert(id); order += id; bodies.insert(id.substr(0, id.find('_'))); }
        orders.insert(order);
        most_bodies = static_cast<int>(bodies.size()) > most_bodies ? static_cast<int>(bodies.size()) : most_bodies;
    }
    for (int n = 1; n <= kMostRivals; ++n) CHECK(counts[n] > 180 && counts[n] < 400);
    CHECK(seen.size() == 7 * 25 - 1 && orders.size() > 3800 && most_bodies == kMostBodies);
    while (change(kLeast, 1, false)) {}                       // 14 rivals: the limit of the bodies never makes it fewer
    for (int i = 0; i < 500; ++i) if (check_draw(draw(pool(5, 5)), 14, 14, 0x7F)) return 1;
    for (int i = 1; i < kClasses; ++i) CHECK(toggle(i));      // bikes alone
    for (int i = 0; i < 500; ++i) if (check_draw(draw(pool(5, 5)), 14, 14, 0x01)) return 1;
    CHECK(draw(pool(1, 3)).size() == 2 && draw({}).empty() && draw({"none", "player"}).empty());   // too few: all there are
    return 0;
}
int seed(const char* path) {
    std::vector<std::string> now, again;
    for (int i = 0; i < 5; ++i) for (const std::string& r : draw(pool(5, 5))) now.push_back(r);
    load();
    for (int i = 0; i < 5; ++i) for (const std::string& r : draw(pool(5, 5))) again.push_back(r);
    CHECK(now == again && now.size() >= 55);
    CHECK(change(kLaps, 1, true) && content(path).find("seed=77\n") != std::string::npos);
    return 0;
}
int file(const char* path) {
    CHECK(same(choice(), 6, "3Dsky_sidewinder_afternoon", 5, 0x60, 9, 9, false) && choice().vehicle == "bigrig02_LV04" && vehicle_fits());
    CHECK(change(kLaps, -1, false));
    CHECK(content(path) == "track=sidewindergulch\ntime=afternoon\nlaps=4\nclasses=atv,mudplugger,bigrig\nrivals_min=9\nrivals_max=9\n"
                           "catch_up=0\nvehicle=bigrig02_LV04\n");
    load();
    CHECK(same(choice(), 6, "3Dsky_sidewinder_afternoon", 4, 0x60, 9, 9, false));
    return 0;
}
// The new file is written, but it cannot take the place of the old one: nothing is left over, and the next choice is saved again.
int blocked(const char* path) {
    const std::string old = content(path), fresh = path + std::string(".new");
    CHECK(old == "laps=2\n" && choice().laps == 2);
#ifdef _WIN32
    std::FILE* const reader = std::fopen(path, "rb");         // Windows replaces no file that is open like this
    CHECK(reader != nullptr);
#else
    const std::string aside = path + std::string(".old");
    std::filesystem::rename(path, aside);
    std::filesystem::create_directory(path);                  // elsewhere no file takes the place of a folder
#endif
    CHECK(change(kLaps, 1, false) && choice().laps == 3);
    CHECK(!std::filesystem::exists(fresh));
#ifdef _WIN32
    std::fclose(reader);
#else
    CHECK(std::filesystem::remove(path));                     // the folder is still there
    std::filesystem::rename(aside, path);
#endif
    CHECK(content(path) == old);
    CHECK(change(kLaps, 1, false) && content(path).find("\nlaps=4\n") != std::string::npos);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) return 2;
    load();
    const std::string state = argv[1];
    if (enabled() != (state != "off")) { std::printf("enabled: %d\n", enabled()); return 1; }
    int bad = 0;
    if (state == "first") bad = first(argv[2]);
    else if (state == "classes") bad = classes(argv[2]);
    else if (state == "rivals") bad = rivals(argv[2]);
    else if (state == "seed") bad = seed(argv[2]);
    else if (state == "file") bad = file(argv[2]);
    else if (state == "blocked") bad = blocked(argv[2]);
    else if (state == "read-only") bad = !change(kLaps, 1, false) || choice().laps != 4;
    else if (state != "off") return 2;
    if (!bad) std::puts("wreckreation: passed");
    return bad;
}
