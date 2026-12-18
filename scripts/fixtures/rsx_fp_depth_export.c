/* Authored depth-export programs through the production fragment decompiler.
 * MOV R1.z, f[TEX0]; MOV R0 (or H0), f[COL0]; END -- under SHADER_CONTROL
 * words with and without the depth-export bits (0x0E), with 32-bit (0x40)
 * and 16-bit colour exports. --plain <ctrl> prints the HLSL for one word. */
#include "rsx_fp_decompiler.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void word(u8 *p, u32 value) {
    value = (value << 16) | (value >> 16);
    p[0] = (u8)(value >> 24);
    p[1] = (u8)(value >> 16);
    p[2] = (u8)(value >> 8);
    p[3] = (u8)value;
}
static void program(u32 ctrl, char *hlsl) {
    u8 code[32] = {0};
    const u32 mov = 1u << 24, input = 1u, swizzle = 0xE4u << 9, exec = 7u << 18;
    const u32 half = (ctrl & 0x40u) ? 0u : (1u << 7);
    /* MOV R1.z, f[TEX0] (input 4): the depth. */
    word(code, mov | (1u << 1) | (1u << 11) | (4u << 13));
    word(code + 4, input | swizzle | exec);
    /* MOV R0/H0, f[COL0] (input 1); END: the colour, in the export file. */
    word(code + 16, mov | half | (15u << 9) | (1u << 13) | 1u);
    word(code + 20, input | swizzle | exec);
    assert(rsx_fp_decompile(code, sizeof code, ctrl, hlsl, 65536) == 2);
}
int main(int argc, char **argv) {
    static char hlsl[65536];
    if (argc == 3 && !strcmp(argv[1], "--plain")) {
        program((u32)strtoul(argv[2], NULL, 16), hlsl);
        fputs(hlsl, stdout);
        return 0;
    }
    const char *e = getenv("RSX_FP_DEPTH_EXPORT");
    const int on = e && *e && strcmp(e, "0") != 0;
    static const u32 words[] = {0x40u, 0x00u, 0x4Eu, 0x0Eu, 0x42u, 0x08u};
    unsigned failures = 0;
    for (unsigned i = 0; i < sizeof words / sizeof words[0]; ++i) {
        const u32 ctrl = words[i];
        program(ctrl, hlsl);
        const int want = on && (ctrl & 0x0Eu);
        const int has = strstr(hlsl, "float depth : SV_DEPTH;") != NULL;
        const int from_r1 = strstr(hlsl, "float _d = r[1].z;") != NULL;
        const int colour = strstr(hlsl, (ctrl & 0x40u) ? "= r[0];" : "= h[0];") != NULL;
        const int ok = has == want && from_r1 == want && colour;
        failures += !ok;
        printf("%s ctrl=0x%02X switch=%d SV_DEPTH=%d depth=R1.z %d colour from %s %d\n",
               ok ? "PASS" : "FAIL", ctrl, on, has, from_r1, (ctrl & 0x40u) ? "R0" : "H0", colour);
    }
    printf("checks=6 failures=%u\n", failures);
    return failures ? 1 : 0;
}
