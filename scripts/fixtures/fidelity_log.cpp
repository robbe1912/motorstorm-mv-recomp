// Fixture of the fidelity log lines (src/motorstorm/fidelity_log.h).
// Usage: fidelity_log <case> [argument]
//   fields   the lines of a tick: their count, their keys, the digits
//   hash H   the hash of the sample equals H (the check computes it in Python)
//   count    the vehicle lines are the vehicles of the sample
//   quaternion  the quaternion of known rotation matrices
//   buffer   a buffer that is too small gives 0
#include "motorstorm/fidelity_log.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {
int failures = 0;
void expect(bool ok, const char* what) {
    if (!ok) {
        std::printf("FIDELITY FAIL %s\n", what);
        ++failures;
    }
}
bool contains(const std::string& text, const char* part) { return text.find(part) != std::string::npos; }
std::size_t count(const std::string& text, const char* head) {
    std::size_t n = 0;
    for (std::size_t at = text.find(head); at != std::string::npos; at = text.find(head, at + 1)) ++n;
    return n;
}

fidelity_log::Sample authored() {
    fidelity_log::Sample s;
    s.tick = 7;
    s.vehicleCount = 2;
    s.vehicles[0].id = 0x00F0C0FFu;
    s.vehicles[0].position[0] = 0.1f;
    s.vehicles[0].position[1] = -1234.5f;
    s.vehicles[0].orientation[3] = 1.0f / 3.0f;
    s.vehicles[0].linear[2] = 12.5f;
    s.vehicles[1].id = 0x00F0C100u;
    s.vehicles[1].angular[0] = -0.03125f;
    s.riderCount = 1;
    s.riders[0].vehicle = 0x00F0C0FFu;
    s.riders[0].character = 0x01020304u;
    s.riders[0].bone[3][2] = 1.5f;
    s.camera = true;
    s.cameraPosition[0] = 100.0f / 3.0f;
    s.cameraDirection[1] = -1.0f;
    return s;
}
} // namespace

int main(int argc, char** argv) {
    const std::string name = argc > 1 ? argv[1] : "";
    char text[fidelity_log::lineBytes];
    if (name == "fields") {
        const auto n = fidelity_log::format(authored(), text, sizeof text);
        const std::string lines(text, n);
        expect(n > 0 && count(lines, "[fid] k=7 h=") == 1, "one [fid] line with the tick");
        expect(count(lines, "\n") == 5, "five lines: tick, two vehicles, one rider, camera");
        // 0.1f prints with its nine digits: the compare of two runs is exact.
        expect(contains(lines, "[fidv] k=7 id=00F0C0FF px=0.100000001 py=-1234.5 pz=0 qx=0 qy=0 qz=0 "
                               "qw=0.333333343 vx=0 vy=0 vz=12.5 wx=0 wy=0 wz=0\n"),
               "vehicle line: keys in order, 9 digits");
        expect(contains(lines, "[fidv] k=7 id=00F0C100 px=0 py=0 pz=0 qx=0 qy=0 qz=0 qw=0 "
                               "vx=0 vy=0 vz=0 wx=-0.03125 wy=0 wz=0\n"),
               "second vehicle line");
        expect(contains(lines, "[fidb] k=7 id=00F0C0FF ch=01020304 b0=0,0,0 b1=0,0,0 b2=0,0,0 "
                               "b3=0,0,1.5\n"),
               "rider line: the bones of the pose");
        expect(contains(lines, "[fidc] k=7 px=33.3333321 py=0 pz=0 dx=0 dy=-1 dz=0\n"),
               "camera line");
        std::fputs(lines.c_str(), stdout);
    } else if (name == "hash") {
        const auto h = fidelity_log::hash(authored());
        std::printf("hash %016llx\n", static_cast<unsigned long long>(h));
        char expected[32];
        std::snprintf(expected, sizeof expected, "%016llx", static_cast<unsigned long long>(h));
        expect(argc > 2 && std::strcmp(argv[2], expected) == 0, "the hash equals the expected value");
    } else if (name == "count") {
        fidelity_log::Sample s;
        s.vehicleCount = 3;
        s.riderCount = 0;
        const auto n = fidelity_log::format(s, text, sizeof text);
        const std::string lines(text, n);
        expect(n > 0 && count(lines, "[fidv] k=0 ") == 3, "three vehicles: three vehicle lines");
        s.vehicleCount = 0;
        const auto m = fidelity_log::format(s, text, sizeof text);
        const std::string none(text, m);
        expect(m > 0 && count(none, "[fidv]") == 0 && count(none, "\n") == 1,
               "no vehicle: only the tick line");
    } else if (name == "quaternion") {
        const float aboutZ[9] = {0, 1, 0, -1, 0, 0, 0, 0, 1};   // columns X, Y, Z: 90 degrees about Z
        const float aboutZBack[9] = {0, -1, 0, 1, 0, 0, 0, 0, 1};
        const float identity[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
        float q[4], back[4], one[4];
        fidelity_log::orientation(aboutZ, q);
        fidelity_log::orientation(aboutZBack, back);
        fidelity_log::orientation(identity, one);
        const auto near = [](float a, float b) { return std::abs(a - b) < 1e-6f; };
        expect(near(q[0], 0.0f) && near(q[1], 0.0f) && near(q[2], 0.70710678f) && near(q[3], 0.70710678f),
               "90 degrees about Z: z = w = 0.7071");
        expect(near(back[0], 0.0f) && near(back[1], 0.0f) && near(back[2], -0.70710678f) &&
                   near(back[3], 0.70710678f),
               "the other way: z = -0.7071");
        expect(near(one[0], 0.0f) && near(one[1], 0.0f) && near(one[2], 0.0f) && near(one[3], 1.0f),
               "identity: w = 1");
    } else if (name == "buffer") {
        const auto n = fidelity_log::format(authored(), text, sizeof text);
        expect(n > 0, "the whole sample fits a line buffer");
        expect(fidelity_log::format(authored(), text, n - 1) == 0, "a buffer one byte too small gives 0");
    } else {
        std::printf("FIDELITY FAIL unknown case %s\n", name.c_str());
        ++failures;
    }
    if (failures) {
        std::printf("FIDELITY %s FAILED (%d)\n", name.c_str(), failures);
        return 1;
    }
    std::printf("FIDELITY %s ok\n", name.c_str());
    return 0;
}
