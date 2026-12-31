/* Portable check of rsx_heap_map.h against a plain list of units.
 * scripts/check_rsx_heap_pool.py compiles it with the production header and
 * with changed copies of it. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_heap_map.h"

#define REQUIRE(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); return 1; } } while (0)

static uint32_t rnd_state = 20261227u;
static uint32_t rnd(uint32_t n) { rnd_state = rnd_state * 1664525u + 1013904223u; return (rnd_state >> 8) % n; }

/* The lowest free range of the model of a heap of `size` units, or -1. */
static int model_take(unsigned char* unit, uint32_t size, uint32_t units)
{
    for (uint32_t at = 0; at + units <= size; at++) {
        uint32_t i = 0;
        while (i < units && !unit[at + i]) i++;
        if (i < units) continue;
        memset(unit + at, 1, units);
        return (int)at;
    }
    return -1;
}

static int heap_of(const uint32_t size)
{
    static rsx_heap_map m;
    static unsigned char unit[RSX_HEAP_UNITS];
    static struct { int first; uint32_t units; } live[RSX_HEAP_UNITS];
    uint32_t count = 0;

    memset(unit, 0, sizeof unit);
    REQUIRE(rsx_heap_map_units(0, size) == 0 && rsx_heap_map_units(1, size) == 1 && rsx_heap_map_units(65536, size) == 1);
    REQUIRE(rsx_heap_map_units(65537, size) == 2 && rsx_heap_map_units((uint64_t)size * 65536u, size) == size);
    REQUIRE(rsx_heap_map_units((uint64_t)size * 65536u + 1u, size) == 0 && rsx_heap_map_units(~UINT64_C(0), size) == 0);

    rsx_heap_map_init(&m, size);
    REQUIRE(m.free_units == size && m.units == size);
    REQUIRE(rsx_heap_map_take(&m, 0) == -1 && rsx_heap_map_take(&m, size + 1u) == -1);
    REQUIRE(rsx_heap_map_take(&m, size) == 0 && !m.free_units && rsx_heap_map_take(&m, 1) == -1);
    REQUIRE(rsx_heap_map_give(&m, 0, size) && m.free_units == size);
    REQUIRE(!rsx_heap_map_give(&m, 0, 1) && m.free_units == size);                         /* free already */
    REQUIRE(rsx_heap_map_take(&m, 3) == 0);
    REQUIRE(!rsx_heap_map_give(&m, 2, 2) && m.free_units == size - 3u);                    /* one unit is free */
    REQUIRE(rsx_heap_map_is_taken(&m, 2) && !rsx_heap_map_is_taken(&m, 3));
    REQUIRE(!rsx_heap_map_give(&m, size, 1) && !rsx_heap_map_give(&m, 1, size) && !rsx_heap_map_give(&m, 0, 0));
    REQUIRE(rsx_heap_map_give(&m, 0, 3));

    /* Random textures of 64 KiB to 8 MiB come and go. Each answer is the lowest free range. */
    for (uint32_t step = 0; step < 60000; step++) {
        const int grow = step / 5000 % 2 == 0;
        if (count && (rnd(100) < (grow ? 35u : 60u))) {
            const uint32_t i = rnd(count);
            REQUIRE(rsx_heap_map_give(&m, (uint32_t)live[i].first, live[i].units));
            memset(unit + live[i].first, 0, live[i].units);
            live[i] = live[--count];
        } else {
            const uint32_t units = rnd(4) ? 1u + rnd(6) : 1u + rnd(128);
            const int want = model_take(unit, size, units), got = rsx_heap_map_take(&m, units);
            if (got != want) { printf("FAIL step %u: %u units at %d, the lowest free range is %d\n", step, units, got, want); return 1; }
            if (got >= 0) { live[count].first = got; live[count++].units = units; }
        }
        uint32_t left = 0;
        for (uint32_t i = 0; i < size; i++) {
            left += !unit[i];
            if (rsx_heap_map_is_taken(&m, i) != unit[i]) { printf("FAIL step %u: unit %u\n", step, i); return 1; }
        }
        REQUIRE(left == m.free_units);
    }
    printf("heap of %u units: 60000 steps, %u ranges at the end\n", size, count);
    return 0;
}

int main(void)
{
    static rsx_heap_map m;
    REQUIRE(RSX_HEAP_UNITS % 64u == 0 && RSX_HEAP_UNIT == 65536u);
    rsx_heap_map_init(&m, RSX_HEAP_UNITS + 64u);
    REQUIRE(m.units == RSX_HEAP_UNITS);                                                    /* never above the map */
    if (heap_of(RSX_HEAP_UNITS) || heap_of(RSX_HEAP_UNITS / 2u)) return 1;
    printf("PASS heap map\n");
    return 0;
}
