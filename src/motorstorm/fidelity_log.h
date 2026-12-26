#pragma once
// The lines of one tick of the physics fidelity test (MS_FIDELITY_LOG=1 of
// vehicle_step_log.cpp). The lines hold raw floats with 9 digits (%.9g), so
// that scripts/fid_compare.py compares two runs field by field. The hash is
// FNV-1a 64 over the raw bytes of the same fields, in the order of the lines.
// The functions write into a buffer of the caller: no heap allocation per
// tick. Positions and velocities are in meters and meters per second, as the
// game holds them.
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace fidelity_log {
constexpr unsigned maxVehicles = 16, bonesPerRider = 4, maxRiders = 32, lineBytes = 16384;

// One vehicle of the vehicle batch: its id, the position of its body, the
// orientation of its body as a quaternion (x, y, z, w), its linear velocity
// and its angular velocity.
struct Vehicle {
    std::uint32_t id = 0;
    float position[3]{}, orientation[4]{}, linear[3]{}, angular[3]{};
};

// One rider: the character and its vehicle, and the positions of its bones
// in the pose (bonesPerRider bones).
struct Rider {
    std::uint32_t vehicle = 0, character = 0;
    float bone[bonesPerRider][3]{};
};

// The state of one tick. `tick` is k, the tick since the countdown end.
struct Sample {
    std::uint64_t tick = 0;
    unsigned vehicleCount = 0, riderCount = 0;
    bool camera = false;
    Vehicle vehicles[maxVehicles];
    Rider riders[maxRiders];
    float cameraPosition[3]{}, cameraDirection[3]{};
};

constexpr std::uint64_t fnvOffset = 14695981039346656037ull, fnvPrime = 1099511628211ull;

inline void fnv(std::uint64_t& value, const void* data, std::size_t bytes) {
    const auto* p = static_cast<const unsigned char*>(data);
    for (std::size_t i = 0; i < bytes; ++i) {
        value ^= p[i];
        value *= fnvPrime;
    }
}

// FNV-1a 64 over the raw bytes of the fields of the lines: for each vehicle
// its id and its 13 floats, for each rider its two ids and its 12 floats,
// then the 6 floats of the camera when the tick has one.
inline std::uint64_t hash(const Sample& s) {
    std::uint64_t h = fnvOffset;
    for (unsigned i = 0; i < s.vehicleCount && i < maxVehicles; ++i) {
        fnv(h, &s.vehicles[i].id, sizeof s.vehicles[i].id);
        fnv(h, s.vehicles[i].position, sizeof s.vehicles[i].position);
        fnv(h, s.vehicles[i].orientation, sizeof s.vehicles[i].orientation);
        fnv(h, s.vehicles[i].linear, sizeof s.vehicles[i].linear);
        fnv(h, s.vehicles[i].angular, sizeof s.vehicles[i].angular);
    }
    for (unsigned i = 0; i < s.riderCount && i < maxRiders; ++i) {
        fnv(h, &s.riders[i].vehicle, sizeof s.riders[i].vehicle);
        fnv(h, &s.riders[i].character, sizeof s.riders[i].character);
        fnv(h, s.riders[i].bone, sizeof s.riders[i].bone);
    }
    if (s.camera) {
        fnv(h, s.cameraPosition, sizeof s.cameraPosition);
        fnv(h, s.cameraDirection, sizeof s.cameraDirection);
    }
    return h;
}

// The quaternion (x, y, z, w) of a rotation matrix. `rotation` holds its
// columns X, Y and Z (column c at 3 c), as the body of the game holds them.
// The branch is a function of the matrix, so equal matrices give equal
// quaternions. A matrix with no sum to take the root of gives zeros.
inline void orientation(const float* rotation, float* q) {
    const auto m = [rotation](unsigned row, unsigned column) { return rotation[3 * column + row]; };
    float s;
    const float trace = m(0, 0) + m(1, 1) + m(2, 2);
    if (trace > 0.0f) {
        s = 2.0f * std::sqrt(1.0f + trace);
        q[3] = 0.25f * s;
        q[0] = (m(2, 1) - m(1, 2)) / s;
        q[1] = (m(0, 2) - m(2, 0)) / s;
        q[2] = (m(1, 0) - m(0, 1)) / s;
        return;
    }
    if (m(0, 0) > m(1, 1) && m(0, 0) > m(2, 2)) {
        s = 1.0f + m(0, 0) - m(1, 1) - m(2, 2);
        if (s > 0.0f) {
            s = 2.0f * std::sqrt(s);
            q[3] = (m(2, 1) - m(1, 2)) / s;
            q[0] = 0.25f * s;
            q[1] = (m(0, 1) + m(1, 0)) / s;
            q[2] = (m(0, 2) + m(2, 0)) / s;
            return;
        }
    } else if (m(1, 1) > m(2, 2)) {
        s = 1.0f + m(1, 1) - m(0, 0) - m(2, 2);
        if (s > 0.0f) {
            s = 2.0f * std::sqrt(s);
            q[3] = (m(0, 2) - m(2, 0)) / s;
            q[0] = (m(0, 1) + m(1, 0)) / s;
            q[1] = 0.25f * s;
            q[2] = (m(1, 2) + m(2, 1)) / s;
            return;
        }
    } else {
        s = 1.0f + m(2, 2) - m(0, 0) - m(1, 1);
        if (s > 0.0f) {
            s = 2.0f * std::sqrt(s);
            q[3] = (m(1, 0) - m(0, 1)) / s;
            q[0] = (m(0, 2) + m(2, 0)) / s;
            q[1] = (m(1, 2) + m(2, 1)) / s;
            q[2] = 0.25f * s;
            return;
        }
    }
    q[0] = q[1] = q[2] = q[3] = 0.0f;
}

// Writes the lines of the tick into out (size bytes) and returns the number
// of bytes. Returns 0 when the buffer is too small.
inline std::size_t format(const Sample& s, char* out, std::size_t size) {
    std::size_t used = 0;
    bool complete = true;
    const auto add = [&](int n) {
        if (n < 0 || static_cast<std::size_t>(n) >= size - used)
            complete = false;
        else
            used += static_cast<std::size_t>(n);
    };
    const auto k = static_cast<unsigned long long>(s.tick);
    add(std::snprintf(out + used, size - used, "[fid] k=%llu h=%016llx\n", k,
                      static_cast<unsigned long long>(hash(s))));
    for (unsigned i = 0; i < s.vehicleCount && i < maxVehicles; ++i) {
        const Vehicle& v = s.vehicles[i];
        add(std::snprintf(out + used, size - used,
                          "[fidv] k=%llu id=%08X px=%.9g py=%.9g pz=%.9g qx=%.9g qy=%.9g qz=%.9g qw=%.9g "
                          "vx=%.9g vy=%.9g vz=%.9g wx=%.9g wy=%.9g wz=%.9g\n",
                          k, static_cast<unsigned>(v.id), v.position[0], v.position[1], v.position[2],
                          v.orientation[0], v.orientation[1], v.orientation[2], v.orientation[3],
                          v.linear[0], v.linear[1], v.linear[2], v.angular[0], v.angular[1],
                          v.angular[2]));
    }
    for (unsigned i = 0; i < s.riderCount && i < maxRiders; ++i) {
        const Rider& r = s.riders[i];
        add(std::snprintf(out + used, size - used,
                          "[fidb] k=%llu id=%08X ch=%08X b0=%.9g,%.9g,%.9g b1=%.9g,%.9g,%.9g "
                          "b2=%.9g,%.9g,%.9g b3=%.9g,%.9g,%.9g\n",
                          k, static_cast<unsigned>(r.vehicle), static_cast<unsigned>(r.character),
                          r.bone[0][0], r.bone[0][1], r.bone[0][2], r.bone[1][0], r.bone[1][1],
                          r.bone[1][2], r.bone[2][0], r.bone[2][1], r.bone[2][2], r.bone[3][0],
                          r.bone[3][1], r.bone[3][2]));
    }
    if (s.camera) {
        add(std::snprintf(out + used, size - used,
                          "[fidc] k=%llu px=%.9g py=%.9g pz=%.9g dx=%.9g dy=%.9g dz=%.9g\n", k,
                          s.cameraPosition[0], s.cameraPosition[1], s.cameraPosition[2],
                          s.cameraDirection[0], s.cameraDirection[1], s.cameraDirection[2]));
    }
    return complete ? used : 0;
}

// Writes the lines of the tick to stderr with one write. Returns false when
// the buffer is too small.
inline bool print(const Sample& s) {
    static thread_local char line[lineBytes];
    const std::size_t bytes = format(s, line, sizeof line);
    return bytes && std::fwrite(line, 1, bytes, stderr) == bytes;
}
} // namespace fidelity_log
