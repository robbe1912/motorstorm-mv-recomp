/* Game-free fixture for the counter line [fifocnt] of the vendored
 * cellGcmSys.c (issue 333): one line per flip.
 * argv[1] = block | word: the path of the FIFO decode (RSX_FIFO_BLOCK is read
 * once, so each path is its own process; the caller sets RSX_FIFO_BLOCK=0 for
 * word). The whole production file is compiled in (rsx_fifo_harness.h).
 * The stream holds packets of four data words on subchannel 0, method 0x200:
 * words = 4 per packet. The word of method 0x204 has no method (unknown), so
 * passed = 3 and unknown = 1 per packet. calls = passed in the block path and
 * calls = words in the per-word path.
 * The line prints once per flip, and only a drain prints it:
 *   - a direct flip (the import cellGcmSetFlip): no line at the call; one
 *     line at the next drain boundary, before the words of that pass, with
 *     the words counted since the last line; no second line at a later
 *     boundary;
 *   - an in_fifo flip (gcm_flip_request with in_fifo): one line at its marker
 *     word, with the words before the word; no second line;
 *   - a non-marker flip word: one line at the end of its pass;
 *   - a rejected request: no line.
 * Every line: passed + unknown == words. The thread of a direct flip only
 * sets the flag s_fc_direct_flip; the drain takes it at the boundary.
 * stderr goes to a file (freopen); the lines are read back with sscanf.
 * FAIL lines go to stdout. Prints PASS and exits 0 when no check failed. */
#include <stdatomic.h>
#include "rsx_fifo_harness.h"

#define LOG "rsx_fifo_flip_line.lines.txt"
#define PACKET_WORDS 4u
#define PACKET_HEADER ((PACKET_WORDS << 18) | 0x200u)
#define MAX_LINES 32u

static unsigned long long l_words[MAX_LINES], l_passed[MAX_LINES], l_unknown[MAX_LINES], l_calls[MAX_LINES];
static u32 n_lines;
static unsigned fails;
static u32 calls_per_packet;
static u32 stream[64];

/* Records a failed check and goes on: one run shows every failing case. */
#define EXPECT(cond, what) do { if (!(cond)) { printf("FAIL %s\n", what); fails++; } } while (0)

/* Reads the file back: every [fifocnt] line, in order. Returns 0. */
static int read_lines(void)
{
    fflush(stderr);
    FILE* in = fopen(LOG, "r");
    if (!in) { printf("FAIL the line file opens for reading\n"); fails++; return 1; }
    n_lines = 0;
    char line[512];
    while (fgets(line, sizeof line, in)) {
        if (strncmp(line, "[fifocnt] ", 10)) continue;
        unsigned long long w, p, u, c;
        if (sscanf(line, "[fifocnt] words=%llu passed=%llu unknown=%llu calls=%llu", &w, &p, &u, &c) != 4) {
            printf("FAIL a counter line does not parse\n");
            fails++;
            continue;
        }
        EXPECT(p + u == w, "every line: passed + unknown == words");
        if (n_lines < MAX_LINES) {
            l_words[n_lines] = w; l_passed[n_lines] = p; l_unknown[n_lines] = u; l_calls[n_lines] = c;
            n_lines++;
        }
    }
    fclose(in);
    return 0;
}

/* Line k holds the counts of the given number of packets. */
static void expect_line(u32 k, u32 packets, const char* what)
{
    char msg[96];
    snprintf(msg, sizeof msg, "%s (line %u: %u packets)", what, k, packets);
    EXPECT(k < n_lines && l_words[k] == PACKET_WORDS * packets && l_passed[k] == 3u * packets &&
           l_unknown[k] == packets && l_calls[k] == calls_per_packet * packets, msg);
}

/* Writes n packets into the stream from word at. Returns the word after them. */
static u32 put_packets(u32 at, u32 n)
{
    for (u32 i = 0; i < n; i++) {
        stream[at++] = PACKET_HEADER;
        for (u32 k = 1; k <= PACKET_WORDS; k++) stream[at++] = 0x11110000u + k;
    }
    return at;
}

static void stream_of(u32 n) { fifo_stream(stream, n); }

/* The next drain boundary, then the lines of the file. */
static void boundary(void)
{
    cellGcm_rsx_process_fifo();
    read_lines();
}

int main(int argc, char** argv)
{
    if (argc < 2 || (strcmp(argv[1], "block") && strcmp(argv[1], "word"))) {
        fprintf(stdout, "usage: rsx_fifo_flip_line <block|word>\n");
        return 2;
    }
    calls_per_packet = strcmp(argv[1], "block") ? PACKET_WORDS : PACKET_WORDS - 1u;
    fifo_init();
    s_display_buffer_set[0] = 1;               /* buffer 0 is set, buffer 1 is not */
    fifo_harness_kinds[0x204u >> 2] = 1;       /* method 0x204: no method, so unknown */
    FILE* sink = freopen(LOG, "w", stderr);
    CHECK(sink != NULL, "the line file opens for stderr");
    u32 n;

    /* Without a flip there is no line. */
    n = put_packets(0, 3);
    stream_of(n);
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 0, "no flip: no line");

    /* A direct flip through the import cellGcmSetFlip: no line on the thread
     * of the flip. The flip sets the flag. */
    CHECK(cellGcmSetFlip(NULL, 0) == CELL_OK, "direct flip accepted");
    read_lines();
    EXPECT(n_lines == 0, "direct flip: no line on the thread of the flip");
    EXPECT(atomic_load_explicit(&s_fc_direct_flip, memory_order_acquire) == 1, "direct flip: the flip sets the flag");

    /* One line at the next drain boundary, before the words of that pass: it
     * holds the three packets before the flip, not the two of the pass. */
    n = put_packets(0, 2);
    stream_of(n);
    boundary();
    EXPECT(s_fifo_getoff == fifo_put, "direct flip: one pass drains the stream");
    EXPECT(n_lines == 1, "direct flip: one line at the next drain boundary");
    expect_line(0, 3, "direct flip: the line counts the words before the flip");
    EXPECT(atomic_load_explicit(&s_fc_direct_flip, memory_order_acquire) == 0, "direct flip: the drain takes the flag");

    /* No second line at a later boundary. */
    n = put_packets(0, 3);
    stream_of(n);
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 1, "direct flip: no second line at a later boundary");

    /* A drain boundary with an empty stream prints the line of a new flip:
     * the words since the last line (2 + 3 packets). */
    CHECK(cellGcmSetFlip(NULL, 0) == CELL_OK, "second direct flip accepted");
    read_lines();
    EXPECT(n_lines == 1, "second direct flip: no line on the thread of the flip");
    boundary();
    EXPECT(n_lines == 2, "direct flip: the line prints at the boundary of an empty stream");
    expect_line(1, 5, "direct flip: an empty boundary counts the words since the last line");
    n = put_packets(0, 1);
    stream_of(n);
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 2, "direct flip: no line after the boundary of the empty stream");

    /* An in_fifo flip: the request sets no flag; the marker word prints one
     * line with the words before it (1 + 2 packets); the drain stops there. */
    CHECK(gcm_flip_request(0, 1) == CELL_OK, "in_fifo flip accepted");
    read_lines();
    EXPECT(n_lines == 2, "in_fifo flip: no line at the request");
    EXPECT(atomic_load_explicit(&s_fc_direct_flip, memory_order_acquire) == 0, "in_fifo flip: the request sets no flag");
    n = put_packets(0, 2);
    stream[n++] = GCM_FLIP_MARKER | 0u;
    n = put_packets(n, 1);
    stream_of(n);
    boundary();
    EXPECT(s_fifo_getoff == 4u * 11u, "in_fifo flip: the pass stops at the marker word");
    EXPECT(n_lines == 3, "in_fifo flip: one line at the marker word");
    expect_line(2, 3, "in_fifo flip: the line counts the words before the marker word");
    s_flip_pending = 0;                        /* the frame clock took the flip */
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 3, "in_fifo flip: no second line after the marker word");

    /* A non-marker flip word: its request is direct, so the line prints at
     * the end of the pass with the words before it (1 + 1 packets). */
    n = put_packets(0, 1);
    stream[n++] = 0xFEAD0000u;
    n = put_packets(n, 1);
    stream_of(n);
    boundary();
    EXPECT(s_fifo_getoff == 4u * 6u, "non-marker flip word: the pass stops at the flip word");
    EXPECT(n_lines == 4, "non-marker flip word: one line at the end of the pass");
    expect_line(3, 2, "non-marker flip word: the line counts the words before the flip word");
    s_flip_pending = 0;
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 4, "non-marker flip word: no second line after the pass");

    /* A rejected request: no flag and no line, at the request and at the next
     * boundaries. */
    CHECK(cellGcmSetFlip(NULL, 1) == CELL_GCM_ERROR_INVALID_VALUE, "a flip of a buffer that is not set is rejected");
    CHECK(cellGcmSetFlip(NULL, CELL_GCM_MAX_DISPLAY_BUFFER_NUM) == CELL_GCM_ERROR_INVALID_VALUE,
          "a flip of a buffer id out of range is rejected");
    read_lines();
    EXPECT(n_lines == 4, "rejected request: no line at the request");
    EXPECT(atomic_load_explicit(&s_fc_direct_flip, memory_order_acquire) == 0, "rejected request: no flag");
    boundary();
    n = put_packets(0, 2);
    stream_of(n);
    fifo_drain();
    read_lines();
    EXPECT(n_lines == 4, "rejected request: no line at the next boundaries");

    if (fails) { printf("FAIL rsx_fifo_flip_line mode=%s: %u checks\n", argv[1], fails); return 1; }
    printf("PASS rsx_fifo_flip_line mode=%s lines=%u\n", argv[1], n_lines);
    return 0;
}
