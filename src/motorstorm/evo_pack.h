// A packed block of the game's files, 32 KB of a file at most.
//
//   "RA" 0 5, u32 unpacked bytes, u32 packed bytes, u8 0, u8 1 when the bytes are not packed, u16 0, the data
//
// The data is a stream of bytes. Single bits come out of a byte that is taken when they are needed, the lowest first; a
// field of n bits has its highest bit first. Whole bytes are taken from the same stream in between.
//
//   While the next bit is 1, a group: u16 the number of its copies, and three code tables (lengths, literals, distances):
//     u8 entries, 3 bits width of a symbol - 1, 3 bits width of a code length - 1, then for each entry the symbol and
//     the length of its code - 1. The longest codes come first, and the codes count up from 0.
//   A copy: the number of literals by its code and these bytes; a length by its code (255: two bits and a byte more);
//   and for a length above 0 a distance: its code is the number of its bits, the highest is always 1.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace evo_pack {
constexpr std::size_t kHeader = 16;

inline std::uint32_t be32(const std::uint8_t* p) { return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3]; }

class Reader {
public:
    Reader(const std::uint8_t* at, const std::uint8_t* end) : at_(at), end_(end) {}
    std::uint32_t byte() {
        if (at_ < end_) return *at_++;
        bad_ = true;
        return 0;
    }
    std::uint32_t bit() {
        if (!left_) { bits_ = byte(); left_ = 8; }
        const std::uint32_t bit = bits_ & 1u;
        bits_ >>= 1;
        --left_;
        return bit;
    }
    std::uint32_t field(unsigned width) {
        std::uint32_t value = 0;
        while (width--) value = value << 1 | bit();
        return value;
    }
    const std::uint8_t* bytes(std::size_t count) {
        if (count > std::size_t(end_ - at_)) { bad_ = true; return nullptr; }
        const std::uint8_t* const from = at_;
        at_ += count;
        return from;
    }
    bool bad() const { return bad_; }

private:
    const std::uint8_t *at_, *end_;
    std::uint32_t bits_ = 0;
    unsigned left_ = 0;
    bool bad_ = false;
};

// Codes of 1 to 16 bits. The entries of one length are neighbours in the table and in the code.
class Codes {
public:
    bool read(Reader& in) {
        count_ = in.byte();
        const unsigned symbol = in.field(3) + 1, length = in.field(3) + 1;
        std::memset(first_, 0, sizeof first_);
        std::memset(size_, 0, sizeof size_);
        std::uint32_t code = 0;
        unsigned last = 0;
        for (std::uint32_t i = 0; i < count_; ++i) {
            symbol_[i] = static_cast<std::uint8_t>(in.field(symbol));
            const unsigned bits = in.field(length) + 1;
            if (bits > kLongest || (last && bits > last)) return false;
            if (last) code >>= last - bits;
            if (!size_[bits]) { first_[bits] = code; at_[bits] = i; }
            ++size_[bits];
            ++code;
            last = bits;
        }
        return !in.bad();
    }
    // The symbol of the next code; a code that the table does not have ends the block.
    bool next(Reader& in, std::uint32_t& symbol) const {
        std::uint32_t code = 0;
        for (unsigned bits = 1; bits <= kLongest; ++bits) {
            code = code << 1 | in.bit();
            if (code - first_[bits] < size_[bits]) { symbol = symbol_[at_[bits] + code - first_[bits]]; return !in.bad(); }
        }
        return false;
    }

private:
    static constexpr unsigned kLongest = 16;
    std::uint32_t count_ = 0, first_[kLongest + 1], size_[kLongest + 1], at_[kLongest + 1];
    std::uint8_t symbol_[256];
};

// Unpacks one block. The unpacked bytes, or 0 when the block is damaged or does not fit.
inline std::size_t unpack(const std::uint8_t* block, std::size_t size, std::uint8_t* out, std::size_t room) {
    if (size < kHeader || block[0] != 'R' || block[1] != 'A' || block[2] || block[3] != 5) return 0;
    const std::size_t want = be32(block + 4);
    if (!want || want > room) return 0;
    Reader in(block + kHeader, block + size);
    if (block[13]) {
        const std::uint8_t* const from = in.bytes(want);
        if (!from) return 0;
        std::memcpy(out, from, want);
        return want;
    }
    std::size_t done = 0;
    Codes lengths, literals, distances;
    while (in.bit()) {
        std::uint32_t copies = in.byte() << 8;
        copies |= in.byte();
        if (!lengths.read(in) || !literals.read(in) || !distances.read(in)) return 0;
        while (copies--) {
            std::uint32_t run = 0, length = 0, bits = 0;
            if (!literals.next(in, run)) return 0;
            const std::uint8_t* const from = in.bytes(run);
            if (!from || run > want - done) return 0;
            std::memcpy(out + done, from, run);
            done += run;
            if (!lengths.next(in, length)) return 0;
            if (length == 255) { length = in.field(2) << 8; length |= in.byte(); length += 255; }
            if (!length) continue;
            if (!distances.next(in, bits)) return 0;
            const std::size_t back = (bits > 1 ? (bits > 16 ? done : (1u << (bits - 1) | in.field(bits - 1))) : bits) + std::size_t(1);
            if (back > done || length > want - done) return 0;
            for (std::uint32_t i = 0; i < length; ++i, ++done) out[done] = out[done - back];
        }
        if (in.bad()) return 0;
    }
    return done == want && !in.bad() ? done : 0;
}
}  // namespace evo_pack
