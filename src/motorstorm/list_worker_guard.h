/* Stores of the main thread to state that a running list copy may still read
 * (list_worker.cpp). While a copy runs, the first store to a page gives the copy
 * its own page with the old contents. scripts/gen_list_worker.py puts these
 * stores into the functions that change techniques and their parameters. */
#pragma once
#include <stdint.h>
#include "ppu_recomp.h"

/* 0 while no copy runs, else a number that every start raises, and per page
 * the number at its last list_worker_share: only new copies need another look.
 * The main thread writes both. Another thread that comes here may see an old
 * number: list_worker_share then does nothing on it. */
extern "C" uint32_t list_worker_active;
extern "C" uint32_t list_worker_seen[1u << 20];
void list_worker_share(uint32_t page);

static inline uint32_t list_worker_guard(uint64_t address) {
    const uint32_t ea = (uint32_t)address;
    const uint32_t active = __atomic_load_n(&list_worker_active, __ATOMIC_RELAXED);
    if (__builtin_expect(active != 0u, 0) && __atomic_load_n(&list_worker_seen[ea >> 12], __ATOMIC_RELAXED) != active) list_worker_share(ea >> 12);
    return ea;
}
static inline void lwg_write8(uint64_t a, uint64_t v) { vm_write8(list_worker_guard(a), (uint8_t)v); }
static inline void lwg_write16(uint64_t a, uint64_t v) { vm_write16(list_worker_guard(a), (uint16_t)v); }
static inline void lwg_write32(uint64_t a, uint64_t v) { vm_write32(list_worker_guard(a), (uint32_t)v); }
static inline void lwg_write64(uint64_t a, uint64_t v) { vm_write64(list_worker_guard(a), v); }
