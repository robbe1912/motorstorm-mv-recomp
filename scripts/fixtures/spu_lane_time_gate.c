/* spu_lane_time_gate.c -- test vector of the gate of the SPU lane timing option.
 *
 * scripts/check_spu_lane_time_gate.py compiles this file with the production
 * texts of the option word, of lt_enabled and of the LT_DISPATCH macro of
 * spu_drain.c, and with the production word accessors of spu_native_owned.h.
 * lt_dispatch is an authored stub. Its first line is the production line.
 * Then it counts the timed dispatches. The calls of getenv are counted.
 * Mode "first": lt_enabled runs first, then 1000 dispatches.
 * Mode "dispatch": the first dispatch runs before each other call.
 * Mode "fast": lt_off runs first.
 * The environment holds the option unset, "0" or "1".
 * Exit 0 with PASS. A difference prints FAIL and exits 1. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)

static unsigned getenv_calls, fn_calls, entered, timed;

/* The production lt_enabled reads the environment through this count. */
#define getenv counted_getenv
static const char* counted_getenv(const char* name);
typedef struct { int unused; } spu_context;
/* PRODUCTION */
#undef getenv

static const char* counted_getenv(const char* name) { ++getenv_calls; return getenv(name); }

static void target(spu_context* ctx) { (void)ctx; ++fn_calls; }

/* The authored stub of lt_dispatch. */
static void lt_dispatch(spu_context* ctx, void (*fn)(spu_context*))
{
    ++entered;
    if (!lt_enabled()) { fn(ctx); return; }
    ++timed;
    fn(ctx);
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "first";
    const char* option = getenv("SPU_INTERP_STATS");   /* the real getenv: this read is not counted */
    const int on = option && atoi(option) != 0;
    spu_context ctx = {0};
    unsigned n;
    if (strcmp(mode, "dispatch") == 0) {
        /* The word is 0: the dispatch goes through lt_dispatch, and that
         * call reads the option one time. */
        LT_DISPATCH(&ctx, target);
        CHECK(entered == 1);
        CHECK(getenv_calls == 1);
        for (n = 0; n < 1000; ++n) LT_DISPATCH(&ctx, target);
        CHECK(fn_calls == 1001);
        CHECK(timed == (on ? 1001u : 0u));
        CHECK(entered == (on ? 1001u : 1u));
        CHECK(lt_enabled() == on);
        CHECK(getenv_calls == 1);
    } else if (strcmp(mode, "fast") == 0) {
        /* The word is 0: this call reads the option one time, as the test of
         * the fast return did on each thread before the word. */
        CHECK(lt_off() == !on);
        CHECK(getenv_calls == 1);
        for (n = 0; n < 1000; ++n) CHECK(lt_off() == !on);
        CHECK(getenv_calls == 1);
    } else {
        CHECK(lt_enabled() == on);
        CHECK(getenv_calls == 1);
        for (n = 0; n < 1000; ++n) CHECK(lt_enabled() == on);
        CHECK(getenv_calls == 1);
        /* Off: each dispatch is one branch on the word, then the call of fn.
         * On: each dispatch goes through lt_dispatch. */
        for (n = 0; n < 1000; ++n) LT_DISPATCH(&ctx, target);
        CHECK(fn_calls == 1000);
        CHECK(timed == (on ? 1000u : 0u));
        CHECK(entered == (on ? 1000u : 0u));
        CHECK(getenv_calls == 1);
    }
    printf("PASS mode=%s option=%s getenv_calls=%u fn_calls=%u entered=%u timed=%u\n",
           mode, option ? option : "unset", getenv_calls, fn_calls, entered, timed);
    return 0;
}
