/* RSX_FP_HALF_ROUND, as text from the production fragment decompiler. The
 * program reads the switch from its environment, as the title does. --all
 * prints the HLSL of every program: the text without the switch must be the
 * text of a decompiler that does not know it.
 *
 * With 0 most writes of a half register keep the extra bits. These round:
 *   - what a position in a flat or a volume picture is made of (positions);
 *   - what the condition codes of a program that drops pixels are made of
 *     (dropped_pixels);
 *   - a program that writes few half lanes, one with branches, and one with
 *     more than 1024 instructions (whole_programs);
 *   - the alpha of a half export where the alpha test of the draw reads it
 *     (alpha_tests). */
#include "rsx_fp_decompiler.h"
#include "rsx_fp_raw_move_programs.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define END 1u
#define CC (1u << 8)                     /* the result also goes to a condition code */
#define NO_DEST (1u << 30)
#define XYZW (0xFu << 9)
#define X (1u << 9)
#define Y (2u << 9)
#define W (8u << 9)
#define SWZ (0xE4u << 9)
#define LANES(x, y, z, w) (SWZ ^ ((x) << 9 | (y) << 11 | (z) << 13 | (w) << 15))   /* a source with another swizzle */
#define UNIT(n) ((n) << 17)              /* texture unit */
#define CUBE(n) (1u << (n))              /* `pictures`: a cube map, a volume picture */
#define VOLUME(n) (1u << (16 + (n)))
#define CONSTANT 2u                      /* source: the constant behind the instruction */
#define BRANCH (1u << 31)                /* in the word of SRC1 */
#define NEGATE (1u << 17)
#define ABS1 (1u << 18)                  /* |SRC1| */
#define EXEC (7u << 18)
#define WHEN_GT (1u << 20)
#define NEVER 0u
#define HD(n) (((n) << 1) | (1u << 7))   /* destination: H n */
#define RD(n) ((n) << 1)                 /* destination: R n */
#define HS(n) (((n) << 2) | (1u << 8))   /* source: H n */
#define RS(n) ((n) << 2)                 /* source: R n */
#define COL0 1u                          /* source: COL0 */
#define INPUT_COL0 (1u << 13)

enum { MOV = 1, MUL, ADD, MAD, DP3, DP4, MIN = 8, MAX, SLT, SGE, SLE, SGT, SNE, SEQ, FRC, FLR, KIL,
       TEX = 0x17, RCP = 0x1A, RSQ, EX2, LG2, LRP = 0x1F, COS = 0x22, SIN, PK2H, POW = 0x26,
       TXP = 0x18, UP4UB = 0x28, TXL = 0x2F, TXB = 0x31, DP2 = 0x38, NRM, DIV, DIVSQ, LIF, IFE = 2 };

static char hlsl[1 << 19];
static unsigned checks, failures;
static int rounds;     /* the switch: 1 = unset or 1, 0 = the lanes keep their extra bits */
static u32 pictures;   /* the units with a cube map or a volume picture */

static void op(u8 **p, u32 opcode, u32 dst, u32 a, u32 b, u32 c, u32 exec) {
    raw_move_word(*p, (opcode << 24) | INPUT_COL0 | dst);
    raw_move_word(*p + 4, (a ^ SWZ) | exec);
    raw_move_word(*p + 8, b ^ SWZ);
    raw_move_word(*p + 12, c ^ SWZ);
    *p += 16;
}

/* Twelve half lanes that nothing reads: a program with few lanes rounds them all. */
static void fill(u8 **p) {
    for (u32 n = 30; n < 33; ++n) op(p, MOV, HD(n) | XYZW, COL0, 0, 0, EXEC);
}

static void decompile(const u8 *code, const u8 *end) {
    const int n = rsx_fp_decompile_ex(code, (u32)(end - code), 0x40, pictures, hlsl, sizeof hlsl);
    assert(n == (int)((end - code) / 16));
}

static unsigned count(const char *part) {
    unsigned n = 0;
    for (const char *p = strstr(hlsl, part); p; p = strstr(p + 1, part)) ++n;
    return n;
}

static void check(const char *label, int ok) {
    ++checks;
    failures += !ok;
    if (!ok) printf("FAIL %s\n", label);
}

/* The lines of one written half lane: the rounding (only with the switch on),
 * then the packed view with the bits of the rounded value, in both modes. */
static int half_lane(unsigned index, char lane) {
    const unsigned c = (unsigned)(strchr("xyzw", lane) - "xyzw"), ri = index / 2;
    const char rc = "xyzw"[(index & 1) * 2 + c / 2];
    char round[96], packed[256], both[360];
    snprintf(round, sizeof round, "      h[%u].%c = f16tof32(f32tof16(h[%u].%c));\n", index, lane, index, lane);
    snprintf(packed, sizeof packed,
             "      rb[%u].%c = (rb[%u].%c & 0x%08Xu) | ((f32tof16(h[%u].%c) & 65535u) << %u);\n"
             "      r[%u].%c = asfloat(rb[%u].%c);\n",
             ri, rc, ri, rc, c & 1 ? 0xffffu : 0xffff0000u, index, lane, (c & 1) * 16, ri, rc, ri, rc);
    snprintf(both, sizeof both, "%s%s", round, packed);
    return count(packed) == 1 && count(round) == (unsigned)rounds && count(both) == (unsigned)rounds;
}

/* The lanes `keep` of H `index` round where the program writes them. With the
 * switch on all written lanes do. */
static int rounding(unsigned index, const char *written, const char *keep) {
    int ok = 1;
    for (const char *lane = "xyzw"; *lane; ++lane) {
        char line[96];
        unsigned writes_of_it = 0, kept = 0;
        for (const char *c = written; *c; ++c) writes_of_it += *c == *lane;
        for (const char *c = keep; *c; ++c) kept += *c == *lane;
        snprintf(line, sizeof line, "      h[%u].%c = f16tof32(f32tof16(h[%u].%c));\n", index, *lane, index, *lane);
        ok &= count(line) == (rounds ? writes_of_it : kept);
    }
    return ok;
}

static u32 program(unsigned n, u8 *code);

static void writes(void) {
    u8 code[128], *p = code;
    fill(&p);
    op(&p, MOV, HD(5) | XYZW | END, COL0, 0, 0, EXEC);
    decompile(code, p);
    check("a half register gets its four lanes", half_lane(5, 'x') && half_lane(5, 'y') && half_lane(5, 'z') && half_lane(5, 'w'));

    p = code;
    fill(&p);
    op(&p, MOV, HD(2) | X | CC, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(7) | X | END, COL0, 0, 0, WHEN_GT);
    decompile(code, p);
    check("a lane that is written when a condition holds",
          count("      if (_p.x) { h[7].x = _v.x;\n") == 1 && half_lane(7, 'x'));
    check("the condition code of a half register rounds",
          count("cc0.x = h[2].x;") == (unsigned)rounds &&
          count("cc0.x = f16tof32(f32tof16(h[2].x));") == (unsigned)!rounds);

    p = code;
    op(&p, MOV, RD(2) | X | CC, COL0, 0, 0, EXEC);
    op(&p, MOV, X | CC | NO_DEST | END, COL0, 0, 0, EXEC);
    decompile(code, p);
    check("the condition code of a full register, and of no register, stay",
          count("cc0.x = r[2].x;") == 1 && count("cc0.x = _v.x;") == 1);
    check("a full register gives its two halves",
          count("h[4].x = f16tof32(rb[2].x & 65535u);") == 1 && count("h[4].y = f16tof32(rb[2].x >> 16);") == 1);
    check("no rounding without a half register", count("f32tof16(h[") == 0);
}

/* Each operation: how many sources it reads, whether its reads round, and which
 * lanes of each source one lane of the result is made of ("=": the same lane). */
static const struct { u32 opcode; const char *name; unsigned sources; int exact; const char *lanes[3]; } ops[] = {
    {MOV, "MOV", 1, 0, {"="}}, {MUL, "MUL", 2, 0, {"=", "="}}, {ADD, "ADD", 2, 0, {"=", "="}},
    {MAD, "MAD", 3, 0, {"=", "=", "="}}, {DP3, "DP3", 2, 0, {"xyz", "xyz"}}, {DP4, "DP4", 2, 0, {"xyzw", "xyzw"}},
    {MIN, "MIN", 2, 0, {"=", "="}}, {MAX, "MAX", 2, 0, {"=", "="}}, {TEX, "TEX", 1, 0, {"xy"}},
    {RCP, "RCP", 1, 0, {"x"}}, {RSQ, "RSQ", 1, 0, {"x"}}, {EX2, "EX2", 1, 0, {"x"}}, {LG2, "LG2", 1, 0, {"x"}},
    {LRP, "LRP", 3, 0, {"=", "=", "="}}, {COS, "COS", 1, 0, {"x"}}, {SIN, "SIN", 1, 0, {"x"}},
    {POW, "POW", 2, 0, {"x", "x"}}, {TXL, "TXL", 2, 0, {"xy", "x"}}, {TXB, "TXB", 2, 0, {"xy", "x"}},
    {TXP, "TXP", 1, 0, {"xyw"}}, {DP2, "DP2", 2, 0, {"xy", "xy"}}, {NRM, "NRM", 1, 0, {"xyz"}},
    {DIV, "DIV", 2, 0, {"=", "x"}},
    {SLT, "SLT", 2, 1, {"=", "="}}, {SGE, "SGE", 2, 1, {"=", "="}}, {SLE, "SLE", 2, 1, {"=", "="}},
    {SGT, "SGT", 2, 1, {"=", "="}}, {SNE, "SNE", 2, 1, {"=", "="}}, {SEQ, "SEQ", 2, 1, {"=", "="}},
    {FRC, "FRC", 1, 1, {"="}}, {FLR, "FLR", 1, 1, {"="}}, {PK2H, "PK2H", 1, 1, {"xy"}},
    {UP4UB, "UP4UB", 1, 1, {"x"}}, {DIVSQ, "DIVSQ", 2, 1, {"=", "x"}}, {LIF, "LIF", 1, 1, {"yw"}}};

/* Each operation with half sources, with full sources, and with a sign. */
static void reads(void) {
    char label[96], plain[40], rounded[64];
    for (unsigned i = 0; i < sizeof ops / sizeof *ops; ++i) {
        u8 code[64], *p = code;
        op(&p, ops[i].opcode, RD(9) | XYZW | END, HS(11), HS(12), HS(13), EXEC);
        decompile(code, p);
        for (unsigned s = 0; s < ops[i].sources; ++s) {
            const int round_here = !rounds && ops[i].exact;
            snprintf(plain, sizeof plain, "(h[%u]).xyzw", 11 + s);
            snprintf(rounded, sizeof rounded, "(f16tof32(f32tof16(h[%u]))).xyzw", 11 + s);
            snprintf(label, sizeof label, "%s source %u: %s", ops[i].name, s, round_here ? "rounds" : "as it is");
            check(label, (count(plain) > 0) == !round_here && (count(rounded) > 0) == round_here);
        }
        p = code;
        op(&p, ops[i].opcode, RD(9) | XYZW | END, RS(3), RS(4), RS(5), EXEC);
        decompile(code, p);
        snprintf(label, sizeof label, "%s with full registers", ops[i].name);
        check(label, count("f32tof16") == 0 && count("(asfloat(rb[3])).xyzw") > 0);
    }
    u8 code[64], *p = code;
    op(&p, SGT, RD(9) | XYZW | END, HS(11) | NEGATE, HS(12) | ABS1, 0, EXEC);
    decompile(code, p);
    if (rounds)
        check("the signs of a comparison", count("asfloat(asuint((h[11]).xyzw) ^ 0x80000000u)") == 1 && count("abs((h[12]).xyzw)") == 1);
    else
        check("the signs of a comparison come after the rounding",
              count("asfloat(asuint((f16tof32(f32tof16(h[11]))).xyzw) ^ 0x80000000u)") == 1 &&
              count("abs((f16tof32(f32tof16(h[12]))).xyzw)") == 1);
}

/* A position in a picture and all that it is made of. H1, H2 and so on are
 * written once with four lanes, if nothing else is said. */
static void positions(void) {
    static const struct { const char *name; u32 opcode, pictures; const char *lanes; } kinds[] = {
        {"a flat picture", TEX, 0, "xy"}, {"a volume picture", TEX, VOLUME(3), "xyz"},
        {"a cube map", TEX, CUBE(3), ""}, {"a flat picture beside a cube map", TEX, CUBE(2), "xy"},
        {"a flat picture beside a volume picture", TEX, VOLUME(2), "xy"},
        {"a flat picture, divided", TXP, 0, "xyw"}, {"a volume picture, divided", TXP, VOLUME(3), "xyzw"},
        {"a cube map, divided", TXP, CUBE(3), ""},
        {"a flat picture with a bias", TXB, 0, "xy"}, {"a flat picture with a level", TXL, 0, "xy"},
        {"a volume picture with a level", TXL, VOLUME(3), "xyz"}, {"a cube map with a bias", TXB, CUBE(3), ""}};
    char label[128];
    u8 code[512], *p;
    for (unsigned i = 0; i < sizeof kinds / sizeof *kinds; ++i) {
        p = code;
        fill(&p);
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW, COL0, 0, 0, EXEC);
        op(&p, kinds[i].opcode, HD(3) | XYZW | UNIT(3), HS(1), HS(2), 0, EXEC);
        op(&p, ADD, HD(4) | XYZW | END, HS(3), HS(3), 0, EXEC);
        pictures = kinds[i].pictures;
        decompile(code, p);
        snprintf(label, sizeof label, "%s: the position rounds, the rest not", kinds[i].name);
        check(label, rounding(1, "xyzw", kinds[i].lanes) && rounding(2, "xyzw", "") && rounding(3, "xyzw", "") &&
                     rounding(4, "xyzw", "") && rounding(30, "xyzw", ""));
    }
    pictures = 0;

    static rsx_depth_sample_view view[16];
    static rsx_fp_constant_block block;
    u32 constants = 0;
    view[3].enabled = view[3].compare = 1;
    view[3].width = view[3].height = 1024;
    view[3].resource_width = view[3].resource_height = 2048;
    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, TEX, HD(3) | XYZW | UNIT(3) | END, HS(1), 0, 0, EXEC);
    assert(rsx_fp_decompile_buffered_native_depth(code, (u32)(p - code), 0x40, 0, view, hlsl, sizeof hlsl, &constants, &block) == 5);
    check("the depth of a shadow map: the place and the depth round", rounding(1, "xyzw", "xyz") && rounding(3, "xyzw", ""));

    /* Each operation between a register and a position. */
    for (unsigned i = 0; i < sizeof ops / sizeof *ops; ++i)
        for (unsigned lane = 0; lane < 2; ++lane) {
            const char same[2] = {"xy"[lane], 0};
            int ok = 1;
            p = code;
            fill(&p);
            for (u32 n = 11; n < 14; ++n) op(&p, MOV, HD(n) | XYZW, COL0, 0, 0, EXEC);
            op(&p, ops[i].opcode, HD(14) | X << lane, HS(11), HS(12), HS(13), EXEC);
            op(&p, TEX, HD(15) | XYZW | END, HS(14), 0, 0, EXEC);
            decompile(code, p);
            for (unsigned s = 0; s < 3; ++s) {
                const char *lanes = s < ops[i].sources ? ops[i].lanes[s] : "";
                ok &= rounding(11 + s, "xyzw", *lanes == '=' ? same : lanes);
            }
            snprintf(label, sizeof label, "%s between a register and the lane %s of a position", ops[i].name, same);
            check(label, ok && rounding(14, same, same) && rounding(15, "xyzw", ""));
        }

    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(5) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MUL, HD(2) | XYZW, HS(1), HS(1) | LANES(3, 2, 1, 0), 0, EXEC);
    op(&p, TEX, HD(3) | XYZW, HS(2) | LANES(2, 3, 2, 2), 0, 0, EXEC);
    op(&p, MAD, HD(4) | XYZW | END, HS(3), HS(5), HS(2), EXEC);
    decompile(code, p);
    check("a chain with swizzles", rounding(2, "xyzw", "zw") && rounding(1, "xyzw", "xyzw") &&
          rounding(5, "xyzw", "") && rounding(3, "xyzw", "") && rounding(4, "xyzw", ""));

    for (unsigned cube = 0; cube < 2; ++cube) {
        p = code;
        fill(&p);
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        op(&p, TEX, HD(2) | XYZW | UNIT(1), HS(1), 0, 0, EXEC);
        op(&p, ADD, HD(3) | XYZW, HS(2), HS(2), 0, EXEC);
        op(&p, TEX, HD(4) | XYZW | END, HS(3), 0, 0, EXEC);
        pictures = cube ? CUBE(1) : 0;
        decompile(code, p);
        check(cube ? "a position from the colour of a cube map" : "a position from the colour of another picture",
              rounding(1, "xyzw", cube ? "xyz" : "xy") && rounding(2, "xyzw", "xy") &&
              rounding(3, "xyzw", "xy") && rounding(4, "xyzw", ""));
    }
    pictures = 0;

    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MUL, RD(4) | XYZW, HS(1), HS(1), 0, EXEC);
    op(&p, MOV, HD(2) | XYZW, RS(4), 0, 0, EXEC);
    op(&p, TEX, HD(3) | XYZW, HS(2), 0, 0, EXEC);
    op(&p, MOV, HD(5) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, RD(6) | XYZW, HS(5), 0, 0, EXEC);
    op(&p, TEX, HD(7) | XYZW | END, RS(6), 0, 0, EXEC);
    decompile(code, p);
    check("a position through a full register", rounding(1, "xyzw", "xy") && rounding(2, "xyzw", "xy") && rounding(3, "xyzw", ""));
    check("a position in a full register", rounding(5, "xyzw", "xy") && rounding(7, "xyzw", ""));

    p = code;   /* H4 and H5 are the halves of R2 */
    fill(&p);
    op(&p, MOV, HD(4) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(5) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(9) | XYZW, RS(2), 0, 0, EXEC);
    op(&p, TEX, HD(10) | XYZW | END, HS(9) | LANES(1, 2, 0, 0), 0, 0, EXEC);
    decompile(code, p);
    check("a full register that is made of halves", rounding(9, "xyzw", "yz") && rounding(4, "xyzw", "zw") && rounding(5, "xyzw", "xy"));

    p = code;
    fill(&p);
    op(&p, MOV, HD(7) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MUL, RD(2) | XYZW, HS(7), HS(7), 0, EXEC);
    op(&p, TEX, HD(10) | XYZW, HS(4), 0, 0, EXEC);
    op(&p, TEX, HD(11) | XYZW | END, HS(5) | LANES(2, 3, 0, 0), 0, 0, EXEC);
    decompile(code, p);
    check("the halves of a full register", rounding(7, "xyzw", "xw") && rounding(10, "xyzw", "") && rounding(11, "xyzw", ""));

    static const struct { const char *name; u32 exec; const char *keep; } again[] = {
        {"a second write ends the chain", EXEC, "xy"}, {"a second write under a condition does not", WHEN_GT, "xyxy"},
        {"a second write that never happens does not", NEVER, "xy"}};
    for (unsigned i = 0; i < sizeof again / sizeof *again; ++i) {
        p = code;
        fill(&p);
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW, HS(1), 0, 0, again[i].exec);
        op(&p, TEX, HD(3) | XYZW, HS(2), 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW | END, HS(3), 0, 0, EXEC);
        decompile(code, p);
        check(again[i].name, rounding(2, again[i].exec == NEVER ? "xyzwxyzw" : "xyzwxyzwxyzw", again[i].keep) &&
              rounding(1, "xyzw", again[i].exec == NEVER ? "" : "xy") && rounding(3, "xyzw", ""));
    }

    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MUL, HD(2) | XYZW, HS(1), CONSTANT, 0, EXEC);
    op(&p, MOV, HD(2) | XYZW | END, COL0, 0, 0, EXEC);   /* the constant: words of an instruction */
    op(&p, TEX, HD(3) | XYZW | END, HS(2), 0, 0, EXEC);
    assert(rsx_fp_decompile(code, (u32)(p - code), 0x40, hlsl, sizeof hlsl) == 6);
    check("a constant is not an instruction", rounding(1, "xyzw", "xy") && rounding(2, "xyzw", "xy") && rounding(3, "xyzw", ""));
}

/* KIL drops the pixel by a condition code. What the codes are made of rounds, back to the inputs. */
static void dropped_pixels(void) {
    for (unsigned drops = 0; drops < 2; ++drops) {
        u8 code[512], *p = code;
        fill(&p);
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(3) | XYZW, COL0, 0, 0, EXEC);
        op(&p, MAD, HD(4) | XYZW, HS(1), HS(2) | LANES(3, 3, 3, 3), HS(1), EXEC);
        op(&p, SLT, Y | CC | NO_DEST, HS(4), HS(3) | LANES(2, 2, 2, 2), 0, EXEC);
        op(&p, MUL, HD(5) | W | CC, HS(3), HS(3), 0, WHEN_GT);
        op(&p, MOV, HD(6) | XYZW | CC, HS(2), 0, 0, NEVER);
        op(&p, drops ? KIL : 0, NO_DEST, 0, 0, 0, WHEN_GT);
        op(&p, ADD, HD(0) | XYZW | END, HS(4), HS(5), 0, EXEC);
        decompile(code, p);
        check(drops ? "a program that drops pixels: its condition codes are made of rounded lanes" : "a program that drops none",
              count("discard;") == drops &&
              rounding(1, "xyzw", drops ? "y" : "") && rounding(2, "xyzw", drops ? "w" : "") && rounding(3, "xyzw", drops ? "zw" : "") &&
              rounding(4, "xyzw", drops ? "y" : "") && rounding(5, "w", drops ? "w" : "") && rounding(0, "xyzw", "") && rounding(30, "xyzw", ""));
    }
}

/* Programs that round every write. */
static void whole_programs(void) {
    static u8 code[1100 * 16];
    u8 *p = code;
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, RD(5) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(2) | END, COL0, 0, 0, EXEC);          /* no mask: four lanes */
    decompile(code, p);
    check("eight half lanes round", rounding(1, "xyzw", "xyzw") && rounding(2, "xyzw", "xyzw"));
    p = code;
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(3) | X, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(2) | END, COL0, 0, 0, EXEC);
    decompile(code, p);
    check("nine do not", rounding(1, "xyzw", "") && rounding(2, "xyzw", "") && rounding(3, "x", ""));
    p = code;
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(3) | XYZW, COL0, 0, 0, NEVER);
    op(&p, MOV, HD(2) | END, COL0, 0, 0, EXEC);
    decompile(code, p);
    check("lanes that are never written do not count", rounding(1, "xyzw", "xyzw") && rounding(2, "xyzw", "xyzw"));

    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
    const u32 end = 6 * 16 / 4;                          /* the block ends behind the next write */
    raw_move_word(p, IFE << 24 | NO_DEST);
    raw_move_word(p + 4, SWZ | EXEC);
    raw_move_word(p + 8, BRANCH | end);
    raw_move_word(p + 12, end);
    p += 16;
    op(&p, MOV, HD(2) | XYZW, COL0, 0, 0, EXEC);
    op(&p, MOV, HD(3) | XYZW | END, COL0, 0, 0, EXEC);
    decompile(code, p);
    check("a program with a branch rounds", count("    if (true) {\n") == 1 && rounding(1, "xyzw", "xyzw") &&
          rounding(2, "xyzw", "xyzw") && rounding(3, "xyzw", "xyzw") && rounding(30, "xyzw", "xyzw"));

    /* A program of 1024 instructions and one of 1025, and a branch behind them. */
    for (unsigned n = 1024; n < 1027; ++n) {
        p = code;
        fill(&p);
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        while (p < code + (n - 1) * 16) op(&p, MOV, RD(5) | X, COL0, 0, 0, EXEC);
        op(&p, MOV, HD(2) | XYZW | END, COL0, 0, 0, EXEC);
        decompile(code, p);
        check(n == 1024 ? "a program of 1024 instructions is followed" : "a longer one rounds",
              rounding(1, "xyzw", n == 1024 ? "" : "xyzw") && rounding(2, "xyzw", n == 1024 ? "" : "xyzw"));
    }
    /* The text of a program ends at its last instruction, also when more words follow. */
    p = code;
    fill(&p);
    op(&p, MOV, HD(1) | XYZW | END, COL0, 0, 0, EXEC);
    u8 *const end_of_it = p;
    while (p < code + 1100 * 16) op(&p, MOV, HD(2) | XYZW, COL0, 0, 0, EXEC);
    assert(rsx_fp_decompile_ex(code, sizeof code, 0x40, pictures, hlsl, sizeof hlsl) == (int)((end_of_it - code) / 16));
    check("words behind the end do not count", rounding(1, "xyzw", ""));
}

/* The alpha test of the draw reads the alpha of colour target 0. */
static void alpha_tests(void) {
    static const char *const rounded[2] = {"f16tof32(f32tof16(_rsx_out.a))", "f16tof32(f32tof16(_rsx_out.t0.a))"};
    static const char *const plain[2] = {"(_rsx_out.a ", "(_rsx_out.t0.a "};
    for (unsigned half = 0; half < 2; ++half)
        for (unsigned targets = 0; targets < 2; ++targets)
            for (unsigned buffered = 0; buffered < 2; ++buffered) {
                u8 code[256], *p = code;
                char label[96], text[160];
                fill(&p);
                op(&p, MOV, (half ? HD(0) : RD(0)) | XYZW | (targets ? 0 : END), COL0, 0, 0, EXEC);
                if (targets) op(&p, MOV, (half ? HD(4) : RD(2)) | XYZW | END, COL0, 0, 0, EXEC);
                assert(rsx_fp_decompile_ex(code, (u32)(p - code), half ? 0 : 0x40, 0, hlsl, sizeof hlsl) == (int)((p - code) / 16));
                check("the colour targets of the program", (count("struct PSOutput {") == 1) == (int)targets);
                assert((buffered ? rsx_fp_apply_alpha_test_buffered(hlsl, sizeof hlsl, 0x204)
                                 : rsx_fp_apply_alpha_test(hlsl, sizeof hlsl, 0x204, 0.5f)) == 1);
                const int round_here = !rounds && half;
                snprintf(text, sizeof text, "    if (!(%s > _rsx_alpha_ref)) discard;\n", round_here ? rounded[targets] : targets ? "_rsx_out.t0.a" : "_rsx_out.a");
                snprintf(label, sizeof label, "the alpha test of a %s export, %s, %s", half ? "half" : "full", targets ? "two targets" : "one target", buffered ? "buffered" : "constant");
                check(label, count(text) == 1 && count(plain[targets]) == (unsigned)!round_here);
            }
}

/* Programs for the comparison of whole texts. */
static u32 program(unsigned n, u8 *code) {
    u8 *p = code;
    if (n < 0x40) {
        op(&p, MOV, HD(n & 7) | (n % 15 + 1) << 9 | (n & 8 ? CC : 0), COL0, 0, 0, EXEC);
        op(&p, n % 2 ? SGE : MUL, HD(3) | XYZW, HS(n & 7), HS(3), 0, n & 16 ? WHEN_GT : EXEC);
        op(&p, n % 3 ? FRC : ADD, (n & 32 ? RD(2) : HD(4)) | XYZW, HS(3), RS(1), 0, EXEC);
        op(&p, LRP, HD(0) | XYZW | END, HS(4), HS(3), RS(0), EXEC);
    } else {
        op(&p, MOV, HD(1) | XYZW, COL0, 0, 0, EXEC);
        op(&p, n & 1 ? MUL : ADD, HD(2) | (n % 15 + 1) << 9, HS(1), HS(1) | LANES(1, 2, 3, 0), 0, n & 4 ? WHEN_GT : EXEC);
        op(&p, n & 8 ? TXP : TEX, (n & 2 ? RD(4) : HD(6)) | XYZW, HS(2), 0, 0, EXEC);
        op(&p, MAD, HD(0) | XYZW | END, n & 2 ? RS(4) : HS(6), HS(1), HS(2), EXEC);
    }
    return (u32)(p - code);
}

int main(int argc, char **argv) {
    const char *value = getenv("RSX_FP_HALF_ROUND");
    rounds = !value || strcmp(value, "0") != 0;
    if (argc == 2 && !strcmp(argv[1], "--all")) {
        for (unsigned n = 0; n < 0x60; ++n) {
            u8 code[64];
            decompile(code, code + program(n, code));
            printf("--- %u\n%s", n, hlsl);
        }
        return 0;
    }
    writes();
    reads();
    positions();
    dropped_pixels();
    whole_programs();
    alpha_tests();
    printf("checks=%u failures=%u\n", checks, failures);
    return failures ? 1 : 0;
}
