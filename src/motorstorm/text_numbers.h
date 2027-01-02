// Numbers of the game's text files, read as the C++ library of the title reads them.
//
// A float goes through num_get::_Getffld, _Stoflt, _Stof and _FDtentox there: the first nine digits become one integer,
// filled up with zeros to nine digits, and a product of the powers 1e1, 1e2, 1e4, 1e8 and 1e16 scales it in single
// precision. The result is not always the nearest float, so strtof is no substitute.
//
// Only the plain form is read: an optional '-', digits, a fraction, an exponent, and white space behind it that is in the
// buffer already. For each other text the functions return false and the caller runs the original.
#pragma once
#include <cfloat>
#include <cstdint>

namespace text_numbers {
inline bool space(int c) { return c == ' ' || (c >= 9 && c <= 13); }
inline bool digit(int c) { return c >= '0' && c <= '9'; }

// byte(i): the character i of the text, or -1 behind its last one. taken: the characters up to the end of the number.
template <class Byte>
bool read_float(Byte&& byte, float& value, std::uint32_t& taken) {
    static constexpr float kPowers[] = {1e1f, 1e2f, 1e4f, 1e8f, 1e16f};
    static constexpr std::uint32_t kDigits = 9, kFill[] = {1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000};
    std::uint32_t at = 0, chunk = 0, digits = 0;
    int exponent = 0;
    bool any = false, rounded = false;
    while (space(byte(at))) ++at;
    const bool negative = byte(at) == '-';
    if (negative) ++at;
    for (; byte(at) == '0'; ++at) any = true;
    for (; digit(byte(at)); ++at) {
        any = true;
        if (digits < kDigits) { chunk = chunk * 10 + std::uint32_t(byte(at) - '0'); ++digits; continue; }
        ++exponent;
        // The first later digit above 4 rounds up, and not only the tenth one.
        if (!rounded && byte(at) > '4') { ++chunk; rounded = true; }
    }
    if (byte(at) == '.') {
        ++at;
        if (!digits) for (; byte(at) == '0'; ++at) { any = true; --exponent; }
        for (; digit(byte(at)); ++at) {
            any = true;
            if (digits < kDigits) { chunk = chunk * 10 + std::uint32_t(byte(at) - '0'); ++digits; --exponent; }
        }
    }
    if (!any || at > 40) return false;   // the library keeps 36 digits
    if (byte(at) == 'e' || byte(at) == 'E') {
        ++at;
        const bool below = byte(at) == '-';
        if (below || byte(at) == '+') ++at;
        if (!digit(byte(at))) return false;
        int power = 0;
        for (; digit(byte(at)); ++at) if ((power = power * 10 + (byte(at) - '0')) > 99) return false;
        exponent += below ? -power : power;
    }
    if (!space(byte(at))) return false;
    if (digits) { chunk *= kFill[kDigits - digits]; exponent -= int(kDigits - digits); }
    value = static_cast<float>(chunk);
    if (chunk && exponent) {
        std::uint32_t bits = std::uint32_t(exponent < 0 ? -exponent : exponent);
        if (bits > 31) return false;
        float scale = 1.0f;
        for (int i = 0; bits; ++i, bits >>= 1) if (bits & 1u) scale *= kPowers[i];
        value *= exponent < 0 ? 1.0f / scale : scale;
        // The library reports a range error and stores no value. The smallest result here is 1e-23, far above FLT_MIN.
        if (value > FLT_MAX) return false;
    }
    if (negative) value = -value;
    taken = at;
    return true;
}

// A decimal number of up to nine digits.
template <class Byte>
bool read_int(Byte&& byte, std::int32_t& value, std::uint32_t& taken) {
    std::uint32_t at = 0, digits = 0;
    std::int32_t number = 0;
    while (space(byte(at))) ++at;
    const bool negative = byte(at) == '-';
    if (negative) ++at;
    for (; digit(byte(at)); ++at, ++digits) {
        if (digits == 9) return false;
        number = number * 10 + (byte(at) - '0');
    }
    if (!digits || !space(byte(at))) return false;
    value = negative ? -number : number;
    taken = at;
    return true;
}
}  // namespace text_numbers
