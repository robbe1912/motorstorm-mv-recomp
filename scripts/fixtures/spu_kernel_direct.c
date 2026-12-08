/* Behavior check of the direct SPU kernels. scripts/check_spu_kernel_direct.py builds this file
   with the generated synthetic program (the kernel form and the lifted form), the real adapters
   (vehicle_update_adapter.cpp, particle_kernel_adapter.cpp) and the real SPU runtime.

   The synthetic program holds each form of a stop of a kernel:
   - a jump to lifted code in the entry function (depth 0): the lifted code goes on at the stop;
   - an indirect call to lifted code (depth 1): the lifted code runs inside the call of the kernel;
   - a jump to lifted code inside a called function (depth 2);
   - a waiting interrupt at a jump target, at depth 0 and at depth 2.
   Each scenario first runs the lifted entry from the base state: that is the reference. It then
   runs the native entry from the same state. The two contexts must be equal. Both must also equal
   the state that the scenario names: the sums of the registers, the stores of the local store,
   the interrupt state. The counters of the entry name the path.

   Usage: spu_kernel_direct <vehicle|particle> <native|shadow|reference>
   Exit code 0: each scenario passed. */
#define main existing_handoff_main
#include "spu_interpreter_handoff.c"
#undef main

#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "vehicle_update.h"
#include "particle_kernel.h"

typedef struct {
    const char* name;               /* vehicle or particle */
    int image;                      /* the image id of the lifted functions of the program */
    uint32_t entry;                 /* the entry of the kernel */
    uint32_t ret;                   /* the return address of the call of the entry */
    uint32_t ret_a;                  /* the return address of the call of the first called function */
    uint32_t held;                  /* a block that the kernel holds, after the jump of the entry */
    uint32_t lifted_depth2;         /* the lifted block of the stop at depth 2 */
    uint32_t lifted_call;           /* the lifted block of the indirect call (the address in r2) */
    uint32_t other;                 /* the lifted block of a return to another address */
    uint32_t handler;               /* the interrupt handler */
    void (*register_lifted)(void);
    void (*original)(spu_context*); /* the lifted entry: the reference */
    void (*native_entry)(spu_context*); /* the adapter entry */
    void (*counters)(uint64_t* out);
    const char* mode_variable;
} Program;
extern void motorstorm_vehicle_update_entry(spu_context* ctx);
extern void motorstorm_vehicle_update_counters(uint64_t* out);
extern void motorstorm_particle_kernel_entry(spu_context* ctx);
extern void motorstorm_particle_kernel_counters(uint64_t* out);
extern void vehicle_register_lifted(void);
extern void particle_register_lifted(void);
extern void game_original_vehicle_update(spu_context* ctx);
extern void game_original_particle_commands(spu_context* ctx);
#include "direct_programs.h"

/* The code identity test of the game build: the synthetic program is the resident code. */
int game_vehicle_update_code_matches(const spu_context* ctx) { (void)ctx; return 1; }
int game_particle_kernel_code_matches(const spu_context* ctx) { (void)ctx; return 1; }
/* The particle adapter reads its mode through this function in a fixture build. */
const char* motorstorm_particle_fixture_option(const char* name) { return getenv(name); }

enum { STOP0 = 1, ICALL = 2, STOP2 = 4, ROTHER = 8, EVENT = 16 };
typedef struct { uint64_t completed, stops, resumed, compared, fallbacks, mismatches; } Counters;
typedef struct {
    unsigned flags;
    Counters native;     /* the counters of the native entry after the scenario */
    Counters shadow;     /* the counters of the shadow entry after the scenario */
    unsigned interrupts; /* 1: the program takes its interrupt */
} Scenario;
#define COUNTS(a, b, c, d, e, f) {a, b, c, d, e, f}
static const Scenario kScenarios[] = {
    {0, COUNTS(1, 0, 0, 0, 0, 0), COUNTS(0, 0, 0, 1, 0, 0), 0},
    {STOP0, COUNTS(0, 1, 0, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
    {ICALL, COUNTS(1, 0, 1, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
    {STOP2, COUNTS(1, 0, 1, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
    {ICALL | EVENT, COUNTS(0, 1, 1, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 1},
    {ICALL | STOP2 | EVENT, COUNTS(1, 0, 2, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 1},
    {STOP0 | ICALL | STOP2, COUNTS(0, 1, 2, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
    /* A stores r14 over the return address that the entry saved. The entry returns to OTHER then,
       and lifted code sets r0 again. */
    {ROTHER, COUNTS(0, 1, 0, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
    {ROTHER | STOP2, COUNTS(0, 1, 1, 0, 0, 0), COUNTS(0, 0, 0, 0, 1, 0), 0},
};
#define SCENARIOS (sizeof kScenarios / sizeof kScenarios[0])

static spu_context reference, subject;
static uint8_t expected_ls[SPU_LS_SIZE];
static const Program* current;
static int bad;
static const char* mode_name;

static void failed(const Scenario* s, const char* run, const char* what) {
    printf("FAIL %s %s flags=%u: %s run: %s\n", current->name, mode_name, s->flags, run, what);
    ++bad;
}

static void put_ls_word(uint8_t* ls, uint32_t address, uint32_t word) {
    ls[address] = (uint8_t)(word >> 24);
    ls[address + 1] = (uint8_t)(word >> 16);
    ls[address + 2] = (uint8_t)(word >> 8);
    ls[address + 3] = (uint8_t)word;
}

/* The 16 bytes at the address: the value of a register that holds the word in each of its words. */
static void put_ls_register(uint8_t* ls, uint32_t address, uint32_t word) {
    unsigned w;
    for (w = 0; w < 4; ++w) put_ls_word(ls, address + 4 * w, word);
}

/* The state at the entry of the kernel: the link register, a stack pointer, the address of the
   indirect call in r2, and the four switches of the program in r10 to r13. The word at LS 0 is
   `bra 0x600`: the interrupt goes to the handler.
   The stack is at 0x20000. With a stack at the top of the local store (r1 = 0x3F000), a lifted
   run ends with zero in each of the two return address slots. The cause is not known. The top
   4 KB of the local store is the stub page of the policy manager. */
static void base_state(spu_context* c, const Scenario* s) {
    spu_context_init(c, 0);
    c->image_id = current->image;
    c->policy_mode = 1;
    c->status = SPU_STATUS_RUNNING;
    c->int_enable = 1;
    c->event_mask = 2;
    put_ls_word(c->ls, 0, 0x3000C000);
    c->gpr[0]._u32[0] = current->ret;
    c->gpr[1]._u32[0] = 0x20000;
    c->gpr[2]._u32[0] = current->lifted_call;
    c->gpr[10]._u32[0] = (s->flags & STOP0) != 0;
    c->gpr[11]._u32[0] = (s->flags & ICALL) != 0;
    c->gpr[12]._u32[0] = (s->flags & STOP2) != 0;
    c->gpr[13]._u32[0] = (s->flags & EVENT) != 0;
    c->gpr[14]._u32[0] = (s->flags & ROTHER) ? current->other : current->ret;
}

/* The local store at the return: the two return addresses on the stack (of the entry, or OTHER,
   and of the call in A), then the store of each block that ran: the entry (3), A (11), the lifted
   block of the depth 0 stop (0x10), the lifted block of the depth 2 stop (0x20), the lifted call
   (0x30), the interrupt handler (0x40). */
static void expected_local_store(const Scenario* s) {
    memset(expected_ls, 0, sizeof expected_ls);
    put_ls_word(expected_ls, 0, 0x3000C000);
    put_ls_word(expected_ls, 0x1FFF0, (s->flags & ROTHER) ? current->other : current->ret);
    put_ls_word(expected_ls, 0x1FFE0, current->ret_a);
    put_ls_register(expected_ls, 0x30000, 3);
    put_ls_register(expected_ls, 0x30010, 11);
    put_ls_register(expected_ls, 0x30020, (s->flags & STOP0) ? 0x10u : 0u);
    put_ls_register(expected_ls, 0x30030, (s->flags & STOP2) ? 0x20u : 0u);
    put_ls_register(expected_ls, 0x30040, (s->flags & ICALL) ? 0x30u : 0u);
    put_ls_register(expected_ls, 0x30050, s->interrupts ? 0x40u : 0u);
}

/* The state at the return of the entry. Returns the name of the first difference, or NULL. */
static const char* expected_state(const spu_context* c, const Scenario* s) {
    /* r80 to r87: the blocks of the kernel. r87 stays 0 when B jumps. r90 to r92: the lifted blocks.
       r93: the handler changed it, and the return of the interrupt put the registers back. */
    uint32_t sums[14] = {1, 3, 5, 7, 9, 11, 13, 15, 0, 0, 0, 0, 0, 0};
    const uint32_t interrupt_at = (s->flags & STOP2) ? current->lifted_depth2 : current->held;
    unsigned i, w;
    if (c->status != SPU_STATUS_RUNNING) return "status";
    if ((c->pc & 0x3ffffu) != current->ret) return "pc";
    if ((c->gpr[0]._u32[0] & 0x3ffffu) != current->ret) return "r0";
    sums[10] = (s->flags & STOP0) ? 0x10u : 0u;
    sums[11] = (s->flags & STOP2) ? 0x20u : 0u;
    sums[12] = (s->flags & ICALL) ? 0x30u : 0u;
    sums[7] = (s->flags & STOP2) ? 0u : 15u;
    for (i = 0; i < 14; ++i)
        for (w = 0; w < 4; ++w)
            if (c->gpr[80 + i]._u32[w] != sums[i])
                printf("  register r%lu word %lu: 0x%08X, expected 0x%08X\n", (unsigned long)(80 + i),
                       (unsigned long)w, c->gpr[80 + i]._u32[w], sums[i]);
    for (i = 0; i < 14; ++i)
        for (w = 0; w < 4; ++w)
            if (c->gpr[80 + i]._u32[w] != sums[i]) return "registers";
    if (c->event_status != 0 || !c->int_enable || c->irq_saved || c->irq_frame || c->host_depth ||
        c->srr0 != (s->interrupts ? interrupt_at : 0u))
        return "interrupt state";
    if (c->gpr[10]._u32[0] != ((s->flags & STOP0) != 0) || c->gpr[11]._u32[0] != ((s->flags & ICALL) != 0) ||
        c->gpr[12]._u32[0] != ((s->flags & STOP2) != 0) || c->gpr[13]._u32[0] != ((s->flags & EVENT) != 0))
        return "switch registers";
    for (i = 0; i < SPU_LS_SIZE && c->ls[i] == expected_ls[i]; ++i) {}
    if (i == SPU_LS_SIZE) return NULL;
    printf("  r1=0x%05X; local store: byte 0x%05X is 0x%02X, expected 0x%02X; bytes actual/expected:",
           c->gpr[1]._u32[0], i, c->ls[i], expected_ls[i]);
    for (w = 0; w < 16; ++w) printf(" %02X/%02X", c->ls[(i & ~15u) + w], expected_ls[(i & ~15u) + w]);
    printf("\n  stack top actual:");
    for (w = 0; w < 32; ++w) printf(" %02X", c->ls[0x1FFE0 + w]);
    printf("\n  ls is ls_store: %d; 0x30000: %02X%02X%02X%02X\n", c->ls == c->ls_store, c->ls[0x30000],
           c->ls[0x30001], c->ls[0x30002], c->ls[0x30003]);
    return "local store";
}

/* The call bracket of the generated unit: the lifted caller calls the function, then drains to
   the return address. */
static void call_bracket(spu_context* c, void (*entry)(spu_context*)) {
    c->pc = current->entry;
    c->drain_ret_pc = current->ret;
    c->host_depth = 1;
    entry(c);
    spu_drain_call(c, current->ret);
    c->host_depth = 0;
}

#define FIELD(name) {#name, offsetof(spu_context, name), sizeof(((spu_context*)0)->name)}
/* steps: the lifted path counts a step for each block. wi_prev_pc: the particle entry sets it in
   policy mode. ls: each context points it at its own local store. No other field may differ. */
static const struct { const char* name; size_t offset, size; } kIgnored[] = {
    FIELD(steps), FIELD(wi_prev_pc), FIELD(ls)};
static const struct { const char* name; size_t offset, size; } kNamed[] = {
    FIELD(gpr), FIELD(pc), FIELD(status), FIELD(stop_code), FIELD(image_id), FIELD(srr0), FIELD(event_status),
    FIELD(event_mask), FIELD(resv_valid), FIELD(policy_mode), FIELD(host_depth), FIELD(steps), FIELD(int_enable),
    FIELD(irq_saved), FIELD(irq_resume_pc), FIELD(irq_gpr), FIELD(drain_ret_pc), FIELD(resident_task),
    FIELD(module_img_a00)};

static const char* context_differs(const spu_context* a, const spu_context* b, size_t* first) {
    const uint8_t* pa = (const uint8_t*)a;
    const uint8_t* pb = (const uint8_t*)b;
    size_t o, i;
    if (a->ls - a->ls_store != b->ls - b->ls_store) { *first = offsetof(spu_context, ls); return "ls"; }
    for (o = 0; o < sizeof *a; ++o) {
        int ignored = 0;
        for (i = 0; i < sizeof kIgnored / sizeof kIgnored[0]; ++i)
            ignored |= o >= kIgnored[i].offset && o < kIgnored[i].offset + kIgnored[i].size;
        if (!ignored && pa[o] != pb[o]) {
            *first = o;
            for (i = 0; i < sizeof kNamed / sizeof kNamed[0]; ++i)
                if (o >= kNamed[i].offset && o < kNamed[i].offset + kNamed[i].size) return kNamed[i].name;
            return "an unnamed field";
        }
    }
    return NULL;
}

static const Counters* expected_counters(const Scenario* s, const char* mode) {
    static const Counters zero = {0, 0, 0, 0, 0, 0}; /* reference mode */
    return !strcmp(mode, "native") ? &s->native : !strcmp(mode, "shadow") ? &s->shadow : &zero;
}

static int counters_differ(const Counters* a, const Counters* b) {
    return a->completed != b->completed || a->stops != b->stops || a->resumed != b->resumed ||
           a->compared != b->compared || a->fallbacks != b->fallbacks || a->mismatches != b->mismatches;
}

static void set_mode(const Program* p, const char* mode) {
    const char* value = !strcmp(mode, "native") ? "1" : !strcmp(mode, "shadow") ? "shadow" : "0";
#if defined(_WIN32)
    _putenv_s(p->mode_variable, value);
#else
    setenv(p->mode_variable, value, 1);
#endif
}

int main(int argc, char** argv) {
    const Program* p;
    const char* mode;
    size_t i;
    if (argc != 3) {
        fprintf(stderr, "usage: spu_kernel_direct <vehicle|particle> <native|shadow|reference>\n");
        return 2;
    }
    for (p = kPrograms; p < kPrograms + sizeof kPrograms / sizeof kPrograms[0] && strcmp(p->name, argv[1]); ++p) {}
    if (p == kPrograms + sizeof kPrograms / sizeof kPrograms[0] ||
        (strcmp(argv[2], "native") && strcmp(argv[2], "shadow") && strcmp(argv[2], "reference"))) {
        fprintf(stderr, "unknown program or mode\n");
        return 2;
    }
    current = p;
    mode = argv[2];
    mode_name = mode;
    set_mode(p, mode);
    p->register_lifted();
    for (i = 0; i < SCENARIOS; ++i) {
        const Scenario* s = &kScenarios[i];
        Counters before, after, delta;
        const char* what;
        size_t first = 0;
        const char* field;
        unsigned n;
        /* 1. The reference: the lifted entry from the base state. */
        base_state(&reference, s);
        expected_local_store(s);
        call_bracket(&reference, p->original);
        what = expected_state(&reference, s);
        if (what) {
            failed(s, "lifted", what);
            continue;
        }
        /* 2. The subject: the adapter entry from the same state. */
        p->counters((uint64_t*)&before);
        base_state(&subject, s);
        call_bracket(&subject, p->native_entry);
        p->counters((uint64_t*)&after);
        for (n = 0; n < 6; ++n) ((uint64_t*)&delta)[n] = ((uint64_t*)&after)[n] - ((uint64_t*)&before)[n];
        what = expected_state(&subject, s);
        field = context_differs(&reference, &subject, &first);
        if (what || field || g_spu_trampoline_fn || counters_differ(&delta, expected_counters(s, mode))) {
            failed(s, mode, what ? what : field ? field : g_spu_trampoline_fn ? "a trampoline is pending" : "counters");
            if (field) printf("  first different byte: offset %zu of the context\n", first);
            printf("  counters completed=%llu stops=%llu resumed=%llu compared=%llu fallbacks=%llu mismatches=%llu\n",
                   (unsigned long long)delta.completed, (unsigned long long)delta.stops,
                   (unsigned long long)delta.resumed, (unsigned long long)delta.compared,
                   (unsigned long long)delta.fallbacks, (unsigned long long)delta.mismatches);
            continue;
        }
        printf("OK %s %s flags=%u completed=%llu stops=%llu resumed=%llu compared=%llu fallbacks=%llu\n",
               p->name, mode, s->flags, (unsigned long long)delta.completed, (unsigned long long)delta.stops,
               (unsigned long long)delta.resumed, (unsigned long long)delta.compared,
               (unsigned long long)delta.fallbacks);
    }
    if (bad) {
        printf("FAIL spu kernel direct behavior: %s %s, %u of %u scenarios failed\n", p->name, mode, bad,
               (unsigned)SCENARIOS);
        return 1;
    }
    printf("PASS spu kernel direct behavior: %s %s, %u scenarios\n", p->name, mode, (unsigned)SCENARIOS);
    return 0;
}
