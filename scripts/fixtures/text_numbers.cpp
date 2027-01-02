/* Texts go through src/motorstorm/text_numbers.cpp. The "original" here knows the right answer from the file of cases.
 * text_numbers <cases> <mode>: per line: f or i, 1 (read directly) or 0 (left to the original), the bits of the value,
 * the characters taken, and the text in hex. */
#include "ppu_recomp.h"
#include <cstdio>
#include <cstring>
#include <string>
void motorstorm_text_float(ppu_context*);
void motorstorm_text_int(ppu_context*);
std::uint8_t guest[GUEST_BYTES];
/* reader -> stream object, its table -> offset of the state, the state -> buffer, the buffer -> place of the next character and of the end */
constexpr std::uint32_t READER = GUEST + 0x100, OBJECT = GUEST + 0x200, TABLE = GUEST + 0x900, IOS = GUEST + 0xA00, BUFFER = GUEST + 0xB00,
    NEXT = GUEST + 0xC00, END = GUEST + 0xC10, OUT = GUEST + 0xD00, TEXT = GUEST + 0x1000;
static std::uint32_t right, taken, originals; static bool spoil;
static void original(ppu_context* c) {
    ++originals;
    vm_write32(std::uint32_t(c->gpr[4]), right ^ (spoil ? 1u : 0u));
    if (vm_read32(NEXT)) vm_write32(NEXT, vm_read32(NEXT) + taken);
}
void game_original_text_float(ppu_context* c) { original(c); }
void game_original_text_int(ppu_context* c) { original(c); }
static int failed;
static void fail(const char* what, const std::string& text) { if (failed++ < 8) std::printf("FAIL %s: %s\n", what, text.c_str()); }
static void build(const std::string& text) {
    std::memset(guest, 0, sizeof guest); std::memset(at(TEXT, 0x1000), ' ', 0x1000);   // white space behind the buffer does not count
    vm_write32(READER, OBJECT); vm_write32(OBJECT + 0x444, TABLE); vm_write32(TABLE - 12, IOS - (OBJECT + 0x444));
    vm_write32(IOS + 0x10, 0x201); vm_write32(IOS + 0x28, BUFFER); vm_write32(BUFFER + 0x20, NEXT); vm_write32(BUFFER + 0x30, END);
    vm_write32(NEXT, TEXT); vm_write32(END, TEXT + std::uint32_t(text.size()));
    std::memcpy(at(TEXT, std::uint32_t(text.size())), text.data(), text.size());
}
static void call(char kind) {
    ppu_context c{}; for (int i = 0; i < 32; ++i) c.gpr[i] = 0x2222222200000000ull + i;
    c.gpr[3] = 0xFFFFFFFF00000000ull | READER; c.gpr[4] = 0xFFFFFFFF00000000ull | OUT;
    originals = 0; if (kind == 'f') motorstorm_text_float(&c); else motorstorm_text_int(&c);
    if (std::uint32_t(c.gpr[3]) != READER) fail("the reader in r3", "");
    for (int i = 14; i < 32; ++i) if (c.gpr[i] != 0x2222222200000000ull + i) fail("registers", "");
}
int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const bool off = !std::strcmp(argv[2], "0") || !std::strcmp(argv[2], "unset"), compare = !std::strcmp(argv[2], "2");
    std::FILE* f = std::fopen(argv[1], "r"); if (!f) return 2;
    char kind, hex[600]; unsigned direct, value, count, cases = 0;
    while (std::fscanf(f, " %c %u %x %u %599s", &kind, &direct, &value, &count, hex) == 5) {
        std::string text; for (std::size_t i = 0; hex[i] && hex[i + 1] && hex[0] != '-'; i += 2) { unsigned b; std::sscanf(hex + i, "%2x", &b); text += char(b); }
        ++cases; build(text); right = value; taken = count; call(kind);
        if (vm_read32(OUT) != value) fail("value", text + " (" + kind + ")");
        if (vm_read32(NEXT) != TEXT + count) fail("place", text + " (" + kind + ")");
        if (originals != unsigned(off || compare || !direct)) fail(direct ? "read directly" : "left to the original", text + " (" + kind + ")");
    }
    std::fclose(f);
    /* States of the stream in which the original has more to do. */
    struct { const char* name; std::uint32_t place, value; } states[] = {{"an error is set", IOS + 8, 1}, {"hexadecimal", IOS + 0x10, 0x801}, {"white space counts", IOS + 0x10, 0x200},
        {"a tied stream", IOS + 0x2C, 0x100200}, {"no buffer", IOS + 0x28, 0}, {"nothing in the buffer", NEXT, 0}, {"at the end of the buffer", NEXT, TEXT + 5}, {"behind the end", END, TEXT - 1}};
    for (const char kind2 : {'f', 'i'}) {
        build("7 8 9"); right = kind2 == 'f' ? 0x40E00000u : 7u; taken = 1; call(kind2);
        if (originals != unsigned(off || compare)) fail("a plain stream", "");
        for (const auto& s : states) {
            build("7 8 9"); vm_write32(s.place, s.value); right = 0x1234; taken = 0; call(kind2);
            if (originals != 1 || vm_read32(OUT) != 0x1234) fail(s.name, "");
        }
    }
    if (compare) { build("7 8 9"); right = 7; taken = 1; spoil = true; call('i'); spoil = false; build("7 8 9"); taken = 2; call('i'); }   // a wrong value, a wrong place
    std::printf("%u texts, %d failures\n", cases, failed);
    return failed ? 1 : 0;
}
