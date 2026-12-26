/* MS_RENDER_SPLIT: the fixture of the parts of the render section.
 *
 * scripts/check_render_split.py builds it with a copy of src/motorstorm/main_split.h
 * and with render_split_fixture_c.c (a C unit with the same state object).
 * Fake clocks. The script models the hooks of the call sites: the C++ sites
 * with MainSplitPart, the C sites of cellGcmSys.c with a token.
 *
 *   render_split_fixture <expected file>
 *
 * The environment holds MS_MAIN_SPLIT and MS_RENDER_SPLIT. The fixture prints
 * the lines of the two switches, then PASS when they equal the file.
 */
#define MOTORSTORM_MAIN_SPLIT_FIXTURE
#include "main_split.h"

#include <cstdint>
#include <cstdio>
#include <fstream>
#include <sstream>
#include <string>

extern "C" int render_split_c_part(int part);

namespace {

uint64_t now_us = 0, cpu_us = 0;
unsigned long thread_id = 1;
std::string out;
int failures = 0;

/* Sets both clocks. One object for one point of the script. */
struct Clock {
    Clock(uint64_t now, uint64_t cpu) {
        now_us = now;
        cpu_us = cpu;
    }
};

/* The C sites of cellGcmSys.c: the token of main_split_part_enter. */
int tokens[MS_PART_DEPTH_MAX + 1];
int open_parts = 0;

void part_open(int part) { tokens[open_parts++] = main_split_part_enter(part); }
void part_close() { main_split_part_leave(tokens[--open_parts]); }

template <typename Body>
void section(int which, Body body) {
    const MainSplitScope main_split_section(which);
    body();
}

/* An HLE call: from the enter to the leave of its hook. */
template <typename Body>
void hle_call(Body body) {
    const MainSplitPart main_split_part(MS_PART_HLE);
    body();
}

void expect(bool condition, const char* what) {
    if (!condition) {
        ++failures;
        out += std::string("FAIL ") + what + "\n";
    }
}

/* The frames. A clock value is (wall, cpu) in microseconds. The frame section
 * opens at the clock that stands before the frame. */

/* One part inside another, and a part inside a C site. */
void frame_one() {
    Clock(0, 0);
    section(MS_SPLIT_FRAME, [] {
        section(MS_SPLIT_RENDER, [] {
            Clock(100, 100);
            {  // the shadow pass scope: the marker wait runs inside it
                const MainSplitPart main_split_part(MS_PART_SHADOW);
                Clock(150, 150);
                part_open(MS_PART_WAIT);
                Clock(500, 400);
                part_close();  // wait: 350/250
                Clock(600, 450);
            }  // shadow: (500 - 350)/(350 - 250) = 150/100
            Clock(700, 600);
            hle_call([] { Clock(800, 700); });  // hle: 100/100
            Clock(900, 800);
            part_open(MS_PART_HOST);            // the pump: a C site
            Clock(950, 850);
            hle_call([] { Clock(990, 890); });  // hle inside the pump: 40/40
            Clock(1000, 900);
            part_close();                       // host: 60/60
            Clock(1100, 1000);
            {
                const MainSplitPart main_split_part(MS_PART_BINDAUTO);
                Clock(1200, 1090);              // bindauto: 100/90
            }
            Clock(2000, 1800);
        });                                     // render: 2000/1800
        Clock(2100, 1850);
    });
}

/* Another thread, a wrong token, the C unit, and a part that stays open. */
void frame_two() {
    Clock(10000, 9000);
    section(MS_SPLIT_FRAME, [] {
        section(MS_SPLIT_RENDER, [] {
            Clock(10100, 9000);
            part_open(MS_PART_SHADOW);
            /* Another thread inside the render section: no part. */
            thread_id = 2;
            Clock(10150, 9050);
            part_open(MS_PART_HLE);
            Clock(10160, 9055);
            part_close();
            {
                const MainSplitPart main_split_part(MS_PART_HLE);
                Clock(10170, 9058);
            }
            thread_id = 1;
            /* A token that is not the open part closes nothing. */
            main_split_part_leave(5);
            expect(g_main_split.part_depth == (tokens[0] ? 1 : 0), "the part of the owner stays open");
            Clock(10200, 9100);
            part_close();  // shadow: 100/100
            /* The C unit of the game: the same state. Both units start the same part. */
            const int c_token = render_split_c_part(MS_PART_HLE);
            const int cpp_token = main_split_part_enter(MS_PART_HLE);
            main_split_part_leave(cpp_token);
            char shared[96];
            snprintf(shared, sizeof shared, "the C unit and the C++ unit share one state: c=%d cpp=%d depth=%d",
                     c_token, cpp_token, g_main_split.part_depth);
            expect(c_token == cpp_token && cpp_token == (g_main_split.part_mode == MS_SPLIT_ON ? 1 : 0), shared);
            /* A part that stays open ends with the render section. */
            Clock(10250, 9150);
            part_open(MS_PART_WAIT);
            Clock(10400, 9300);
        });  // wait: 150/150; render: 400/300
        open_parts = 0;  // the render section closed the part that stayed open
        Clock(10450, 9320);
    });
}

/* The parts inside parts, up to the maximum. Every part keeps 10/5 of its own. */
void frame_three() {
    Clock(20000, 20000);
    section(MS_SPLIT_FRAME, [] {
        section(MS_SPLIT_RENDER, [] {
            for (int i = 0; i < MS_PART_DEPTH_MAX; ++i) {
                Clock((uint64_t)(20010 + 10 * i), (uint64_t)(20005 + 5 * i));
                part_open(i % MS_PART_COUNT);
            }
            /* The next part is over the maximum: no part, and its leave closes nothing. */
            Clock(20090, 20045);
            part_open(MS_PART_HLE);
            expect(tokens[open_parts - 1] == 0, "the ninth part gets no token");
            part_close();
            for (int i = 0; i < MS_PART_DEPTH_MAX; ++i) {
                Clock(20090, 20045);
                part_close();
            }
            Clock(20200, 20100);
        });  // render: 200/100
    });
}

}  // namespace

extern "C" uint64_t main_split_fixture_now_us(void) { return now_us; }
extern "C" uint64_t main_split_fixture_cpu_us(void) { return cpu_us; }
extern "C" unsigned long main_split_fixture_thread(void) { return thread_id; }
extern "C" void main_split_emit(const char* line) {
    out += line;
    out += '\n';
}

int main(int argc, char** argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: render_split_fixture <expected file>\n");
        return 2;
    }
    /* Hooks outside every section: no part. */
    Clock(0, 0);
    part_open(MS_PART_HLE);
    Clock(30, 20);
    part_close();
    expect(render_split_c_part(MS_PART_HLE) == 0, "no part outside a section");

    frame_one();
    frame_two();
    frame_three();

    /* A hook after every render section closed: no part. */
    Clock(30000, 30000);
    hle_call([] { Clock(30030, 30020); });
    expect(render_split_c_part(MS_PART_HLE) == 0, "no part after the render section");

    /* The line prints at the end of a frame one second after the last line. */
    Clock(1100000, 900000);
    section(MS_SPLIT_FRAME, [] { section(MS_SPLIT_RENDER, [] {}); });
    Clock(2100000, 2000000);
    section(MS_SPLIT_FRAME, [] {
        section(MS_SPLIT_RENDER, [] { hle_call([] { Clock(2100100, 2000080); }); });
    });

    std::ifstream expected_file(argv[1]);
    std::stringstream expected;
    expected << expected_file.rdbuf();
    fputs(out.c_str(), stdout);
    if (failures || out != expected.str()) {
        fprintf(stderr, "FAIL render split: %d failed checks, expected:\n%s\n", failures, expected.str().c_str());
        return 1;
    }
    puts("PASS");
    return 0;
}
