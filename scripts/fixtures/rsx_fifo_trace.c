/* Game-free fixture for the FIFO trace ring in the vendored cellGcmSys.c.
 * argv[1] = off | on (GCM_RECDBG is read once, so each mode is its own
 * process). The stream holds 200 headers with a count of 0: the walker
 * consumes one word per header and calls no decoder.
 * Prints PASS or "FAIL <check>" and exits nonzero on failure. */
#include "rsx_fifo_harness.h"

#define N 200u

static u32 words[N];

int main(int argc, char** argv)
{
    if (argc < 2) { fprintf(stdout, "usage: rsx_fifo_trace <off|on>\n"); return 2; }
    const int on = !strcmp(argv[1], "on");
    for (u32 i = 0; i < N; i++) words[i] = 0x40000000u | ((4u * i + 0x100u) & 0x1FFCu);
    fifo_init();
    memset(s_tr_off, 0xAB, sizeof s_tr_off);
    memset(s_tr_w, 0xCD, sizeof s_tr_w);
    s_tr_i = 0;
    fifo_stream(words, N);
    const u32 calls = fifo_drain();
    CHECK(calls > 0, "walker runs");
    CHECK(s_fifo_getoff == 4u * N, "walker consumes the stream");
    if (!on) {
        CHECK(s_tr_i == 0, "off: the ring index does not move");
        for (u32 k = 0; k < GCM_TRACE_N; k++) {
            CHECK(s_tr_off[k] == 0xABABABABu, "off: the offset ring keeps its fill");
            CHECK(s_tr_w[k] == 0xCDCDCDCDu, "off: the word ring keeps its fill");
        }
    } else {
        CHECK(s_tr_i == N, "on: one ring entry per word");
        for (u32 t = 0; t < GCM_TRACE_N; t++) {
            const u32 k = (s_tr_i + t) % GCM_TRACE_N, i = N - GCM_TRACE_N + t;
            CHECK(s_tr_off[k] == 4u * i, "on: the offsets are the last 64 words in order");
            CHECK(s_tr_w[k] == words[i], "on: the words are the last 64 words in order");
        }
        /* The reader prints the ring: one [FIFOSTEP] line per entry. */
        FILE* sink = freopen("rsx_fifo_trace.dump.txt", "w", stderr);
        CHECK(sink != NULL, "on: the dump file opens");
        gcm_fifo_dump_around(4u * N);
        fclose(sink);
        FILE* in = fopen("rsx_fifo_trace.dump.txt", "r");
        CHECK(in != NULL, "on: the dump file reads back");
        u32 lines = 0, ordered = 0;
        char line[512];
        while (fgets(line, sizeof line, in)) {
            if (!strstr(line, "[FIFOSTEP] io=")) continue;
            lines++;
            const u32 i = N - GCM_TRACE_N + ordered;
            if (ordered < GCM_TRACE_N) {
                char head[64];
                snprintf(head, sizeof head, "[FIFOSTEP] io=%08X w=%08X ", 4u * i, words[i]);
                if (!strncmp(line, head, strlen(head))) ordered++;
            }
        }
        fclose(in);
        CHECK(lines == GCM_TRACE_N, "on: the dump has 64 lines");
        CHECK(ordered == GCM_TRACE_N, "on: the dump prints the last 64 words in order");
    }
    printf("PASS mode=%s\n", argv[1]);
    return 0;
}
