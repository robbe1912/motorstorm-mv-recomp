/* Hand-written form of one block of the particle job kernel (jobmod 556b30b5e654_e12e20): the
   box collision loop at LS 0x0A87C and its step at LS 0x0A86C of the function at LS 0x0A700.
   particle_kernel.c includes this file after its generated functions. The generated function at
   LS 0x0A700 ends with a jump to pk_box_loop. The entry table of the kernel routes LS 0x0A87C to
   pk_box_loop and LS 0x0A86C to pk_box_step. The lifted pair (pk_b_00A87C, pk_b_00A86C) stays in
   particle_kernel.c as the reference of scripts/check_particle_kernel.py. No entry of the table
   points to it.
   The block tests each record of a particle batch against one box. A record with flag word 0
   takes the step only (the skip path). A flagged record goes through the slab test (the hot
   path). A record inside the box writes a contact and can remove the record (the cold path).
   The hand-written form gives the state of the lifted pair byte for byte: all 128 registers and
   the whole local store, at the return and at each stop of an interrupt. It reaches that with
   these parts.
   - pk_box_test runs the hot path on variables. Word 3 of the square of the length and of the
     normalized direction is 1.0f. In the lifted code word 3 holds a NaN or an infinity there, and
     its results call the float fixups. Word 3 reaches no decision and no store: the tests and the
     contact read word 0 to word 2 only. The float helpers stay in the order of the lifted code,
     so word 0 to word 2 are exact.
   - pk_box_lifted_tail runs the lifted statements from the direction to the end of the slab test
     on the registers of the state, without the change of word 3. It is cold. The cold path calls
     it before it starts, so the cold path reads the registers that the lifted code has at that
     point. pk_box_park calls it when the block stops or leaves, so r2 to r14 hold the values of
     the lifted code there.
   - The stores, the count of the records, the interrupt points, the call of the list write and
     the registers r80 to r127 are those of the lifted pair. r3 to r79 hold values of the lifted
     code at each stop and at the return. */
#ifndef MOTORSTORM_PARTICLE_BOX_COLLISION_LOOP_H
#define MOTORSTORM_PARTICLE_BOX_COLLISION_LOOP_H

#ifndef PK_INTR
#error "particle_kernel.c includes this file after its generated functions"
#endif

#include <stdint.h>

/* How a turn of the loop ended. */
enum {
    PK_BOX_SKIP = 0,     /* flag word 0: the turn took the step only */
    PK_BOX_OUTSIDE = 1,  /* the slabs do not overlap: the first test of the hot path stopped it */
    PK_BOX_BEHIND = 2,   /* the entry is not above 0: the second test of the hot path stopped it */
    PK_BOX_HIT = 3,      /* pk_box_test passed: the loop then runs the cold path */
    PK_BOX_COLD = 4      /* the record reached the cold path */
};

/* The turn that the loop parked when it stopped or left. r12 and r13 are the direction and the
   start of that turn. */
typedef struct {
    u128 r12;
    u128 r13;
    int kind;
} pk_box_turn_t;

/* The lifted statements from the direction (r12) and the start (r13) to the test `stop`: the
   registers r2 to r14 then hold the values of the lifted code after that test. stop is
   PK_BOX_OUTSIDE or PK_BOX_BEHIND. */
static __attribute__((noinline, cold)) void pk_box_lifted_tail(MotorstormParticleState* s, u128 r12, u128 r13,
                                                               int stop) {
    u128* const g = s->gpr;
    g[14] = spu_il(0);
    g[10] = spu_ilhu(0xBF80);
    g[13] = r13;
    g[9] = spu_fs(spu_xor(pk_read(s, g[82]._u32[0] + 0x50), spu_ilhu(0x8000)), r13);
    g[7] = spu_fs(pk_read(s, g[82]._u32[0] + 0x50), r13);
    g[12] = r12;
    g[5] = spu_fm(g[12], g[12]);
    g[4] = spu_rotqbyi(g[12], 4);
    g[4] = spu_fma(g[4], g[4], g[5]);
    g[3] = spu_rotqbyi(g[4], 8);
    g[3] = spu_fa(g[3], g[4]);
    g[2] = spu_frsqest(g[3]);
    g[2] = spu_fi(g[3], g[2]);
    g[3] = spu_fm(g[2], g[3]);
    g[4] = spu_fm(g[2], g[98]);
    g[3] = spu_fnms(g[2], g[3], g[87]);
    g[3] = spu_fma(g[3], g[4], g[2]);
    g[4] = spu_fsmbi(0x0);
    g[3] = spu_fm(g[12], g[3]);
    g[4] = spu_fcgt(g[4], g[3]);
    g[2] = spu_frest(g[3]);
    g[2] = spu_fi(g[3], g[2]);
    g[3] = spu_fnms(g[3], g[2], g[87]);
    g[3] = spu_fma(g[3], g[2], g[2]);
    g[9] = spu_fm(g[9], g[3]);
    g[7] = spu_fm(g[7], g[3]);
    g[6] = spu_selb(g[9], g[7], g[4]);
    g[7] = spu_selb(g[7], g[9], g[4]);
    g[5] = spu_ori(g[6], 0);
    g[3] = spu_rotqbyi(g[6], 4);
    g[8] = spu_ori(g[7], 0);
    g[4] = spu_rotqbyi(g[7], 4);
    g[6] = spu_rotqbyi(g[6], 8);
    g[7] = spu_rotqbyi(g[7], 8);
    g[2] = spu_fcgt(g[3], g[5]);
    g[9] = spu_fcgt(g[5], g[4]);
    g[5] = spu_selb(g[5], g[3], g[2]);
    g[11] = spu_shlqbyi(g[6], 0);
    g[2] = spu_ilhu(0x3F80);
    g[3] = spu_fcgt(g[3], g[8]);
    g[2] = spu_selb(g[2], g[10], g[9]);
    g[6] = spu_fcgt(g[8], g[4]);
    g[2] = spu_selb(g[2], g[10], g[3]);
    g[4] = spu_selb(g[8], g[4], g[6]);
    g[7] = spu_fcgt(g[5], g[7]);
    g[4] = spu_fcgt(g[11], g[4]);
    g[2] = spu_selb(g[2], g[10], g[7]);
    g[3] = spu_fcgt(g[11], g[5]);
    g[2] = spu_selb(g[2], g[10], g[4]);
    g[11] = spu_selb(g[5], g[11], g[3]);
    g[2] = spu_fcgt(g[2], g[14]);
    if (stop == PK_BOX_OUTSIDE) return;
    g[2] = spu_fcgt(g[11], g[14]);
}

/* The state of the lifted code at LS 0x0A86C for a turn of the hot path or a skip turn that
   came after one. r2, r3 and r4 are the values of r2, r3 and r4 of the loop head of the turn.
   exit is the test that stopped the last turn of the hot path, or 0. */
static __attribute__((noinline, cold)) void pk_box_park_slow(MotorstormParticleState* s, u128 r2, u128 r3, u128 r4,
                                                             u128 r12, u128 r13, int exit, int skip) {
    u128* const g = s->gpr;
    pk_box_lifted_tail(s, r12, r13, exit);
    if (skip) { /* the loop head of a skip turn wrote r2, r3 and r4 after that */
        g[2] = r2;
        g[3] = r3;
        g[4] = r4;
    }
}

/* Puts into r2 to r14 the values that the lifted code holds at LS 0x0A86C. turn->kind is how
   the turn ended. exit is the test that stopped an earlier turn of the hot path when no cold
   path ran after it, else 0. r2, r3 and r4 are the values of the loop head of the turn. */
static inline void pk_box_park(MotorstormParticleState* s, u128 r2, u128 r3, u128 r4, const pk_box_turn_t* turn,
                               int exit) {
    u128* const g = s->gpr;
    if (turn->kind == PK_BOX_COLD) return;
    if (turn->kind == PK_BOX_SKIP) {
        if (!exit) {
            g[2] = r2;
            g[3] = r3;
            g[4] = r4;
            return;
        }
        pk_box_park_slow(s, r2, r3, r4, turn->r12, turn->r13, exit, 1);
        return;
    }
    pk_box_park_slow(s, r2, r3, r4, turn->r12, turn->r13, turn->kind, 0);
}

/* The hot path of one flagged record: the slab test. r3 is r3 and r4 is r4 of the loop head.
   *direction and *start get r12 and r13. Returns how the turn ended: PK_BOX_HIT when the record
   is inside the box, else the test that stopped the turn. */
static __attribute__((always_inline)) inline int pk_box_test(MotorstormParticleState* s, u128 r3, u128 r4,
                                                             u128* direction, u128* start) {
    u128* const g = s->gpr;
    const u128 r14 = spu_il(0);
    const u128 r10 = spu_ilhu(0xBF80);
    u128 r2 = pk_read(s, r3._u32[0] + 0x30);              /* position */
    r3 = pk_read(s, g[82]._u32[0] + 0x60);                /* centre */
    r4 = pk_read(s, g[80]._u32[0] + r4._u32[0]);          /* the first 16 bytes of the record */
    u128 r9 = pk_read(s, g[82]._u32[0] + 0x50);           /* half size */
    u128 r7 = r9;
    r2 = spu_fs(r2, r3);                                 /* position - centre */
    r4 = spu_shufb(g[101], r4, g[97]);                    /* word 3 of the start is 1.0 */
    r9 = spu_xor(r9, spu_ilhu(0x8000));                  /* -half size */
    const u128 epsilon = spu_iohl(spu_ilhu(0x33D6), 0xBF94); /* 1e-7 */
    u128 r5 = spu_shufb(r4, r4, g[95]);
    u128 r6 = spu_shufb(r4, r4, g[96]);
    u128 r8 = spu_shufb(r4, r4, g[93]);
    r2 = spu_fa(r2, epsilon);
    r4 = spu_shufb(r4, r4, g[94]);
    r5 = spu_fm(g[90], r5);
    r6 = spu_fm(g[91], r6);
    r2 = spu_shufb(r14, r2, g[97]);                      /* word 3 of the direction is 0 */
    r8 = spu_fma(g[88], r8, r5);
    r4 = spu_fma(g[89], r4, r6);
    r3 = spu_shufb(r2, r2, g[96]);
    r5 = spu_shufb(r2, r2, g[95]);
    r6 = spu_shufb(r2, r2, g[93]);
    r2 = spu_shufb(r2, r2, g[94]);
    r3 = spu_fm(g[91], r3);
    r5 = spu_fm(g[90], r5);
    const u128 r13 = spu_fa(r4, r8);                     /* start */
    r2 = spu_fma(g[89], r2, r3);
    r6 = spu_fma(g[88], r6, r5);
    r9 = spu_fs(r9, r13);
    r7 = spu_fs(r7, r13);
    const u128 r12 = spu_fa(r2, r6);                     /* direction */
    *direction = r12;
    *start = r13;
    r5 = spu_fm(r12, r12);
    r4 = spu_rotqbyi(r12, 4);
    r4 = spu_fma(r4, r4, r5);
    r3 = spu_rotqbyi(r4, 8);
    r3 = spu_fa(r3, r4);                                 /* square of the length */
    r3._u32[3] = 0x3F800000u;                            /* word 3: see the head of this file */
    r2 = spu_frsqest(r3);
    r2 = spu_fi(r3, r2);
    u128 length = spu_fm(r2, r3);
    const u128 half = spu_fm(r2, g[98]);
    u128 r3n = spu_fnms(r2, length, g[87]);
    r3n = spu_fma(r3n, half, r2);                        /* reciprocal of the length */
    r3 = spu_fm(r12, r3n);                               /* normalized direction */
    r3._u32[3] = 0x3F800000u;                            /* word 3: see the head of this file */
    const u128 zero = spu_fsmbi(0x0);
    r4 = spu_fcgt(zero, r3);
    r2 = spu_frest(r3);
    r2 = spu_fi(r3, r2);
    r3 = spu_fnms(r3, r2, g[87]);
    r3 = spu_fma(r3, r2, r2);                            /* reciprocal of the normalized direction */
    r9 = spu_fm(r9, r3);
    r7 = spu_fm(r7, r3);
    r6 = spu_selb(r9, r7, r4);
    r7 = spu_selb(r7, r9, r4);
    r5 = spu_ori(r6, 0);
    r3 = spu_rotqbyi(r6, 4);
    r8 = spu_ori(r7, 0);
    r4 = spu_rotqbyi(r7, 4);
    r6 = spu_rotqbyi(r6, 8);
    r7 = spu_rotqbyi(r7, 8);
    r2 = spu_fcgt(r3, r5);
    r9 = spu_fcgt(r5, r4);
    r5 = spu_selb(r5, r3, r2);
    u128 r11 = spu_shlqbyi(r6, 0);
    r2 = spu_ilhu(0x3F80);
    r3 = spu_fcgt(r3, r8);
    r2 = spu_selb(r2, r10, r9);
    r6 = spu_fcgt(r8, r4);
    r2 = spu_selb(r2, r10, r3);
    r4 = spu_selb(r8, r4, r6);
    r7 = spu_fcgt(r5, r7);
    r4 = spu_fcgt(r11, r4);
    r2 = spu_selb(r2, r10, r7);
    r3 = spu_fcgt(r11, r5);
    r2 = spu_selb(r2, r10, r4);
    r11 = spu_selb(r5, r11, r3);
    r2 = spu_fcgt(r2, r14);
    if (r2._u32[0] == 0) return PK_BOX_OUTSIDE;
    r2 = spu_fcgt(r11, r14);
    if (r2._u32[0] == 0) return PK_BOX_BEHIND;
    return PK_BOX_HIT;
}

/* LS 0x0A87C, hand-written: the loop. One turn reads the flag word of the record at r80. The
   step is at the label step: it is the code at LS 0x0A86C. The loop leaves through the epilogue
   pk_b_00ABEC. */
static pk_status pk_box_loop(MotorstormParticleState* s) {
    u128* const g = s->gpr;
    pk_box_turn_t turn;
    u128 r2 = spu_il(0), r3 = spu_il(0), r4 = spu_il(0), r12 = spu_il(0), r13 = spu_il(0);
    int exit = 0;    /* the test that stopped the last turn of the hot path; 0 after a cold path */
    turn.r12 = r12;
    turn.r13 = r13;
    turn.kind = PK_BOX_SKIP;
    for (;;) {
        r2 = pk_read(s, g[81]._u32[0] + g[83]._u32[0]);
        r4 = spu_rotqby(r2, g[83]);                      /* the base of the records */
        r3 = spu_a(g[80], r4);                           /* the address of the record, each word */
        r2 = pk_read(s, r3._u32[0] + g[84]._u32[0]);
        r2 = spu_rotqby(r2, g[84]);                      /* the flag word */
        turn.kind = PK_BOX_SKIP;
        if (r2._u32[0] != 0) {
            turn.kind = pk_box_test(s, r3, r4, &r12, &r13);
            turn.r12 = r12;
            turn.r13 = r13;
            if (turn.kind != PK_BOX_HIT) {
                exit = turn.kind;
            } else {
                /* Collision. The registers of the state take the values of the lifted code. */
                exit = 0;
                turn.kind = PK_BOX_COLD;
                pk_box_lifted_tail(s, r12, r13, PK_BOX_BEHIND);
                g[3] = spu_il(1780);
                g[7] = spu_ila(0x10203);
                g[2] = pk_read(s, g[81]._u32[0] + g[3]._u32[0]);
                g[2] = spu_rotqby(g[2], g[3]);
                g[2] = spu_shufb(g[2], g[2], g[7]);
                g[6] = spu_fm(g[12], g[2]);
                g[5] = spu_fm(g[6], g[6]);
                g[3] = spu_rotqbyi(g[6], 4);
                g[3] = spu_fma(g[3], g[3], g[5]);
                g[4] = spu_rotqbyi(g[3], 8);
                g[4] = spu_fa(g[4], g[3]);
                g[2] = spu_frsqest(g[4]);
                g[2] = spu_fi(g[4], g[2]);
                g[4] = spu_fm(g[2], g[4]);
                g[2] = spu_fnms(g[2], g[4], g[87]);
                g[3] = spu_fm(g[4], g[98]);
                g[2] = spu_fma(g[2], g[3], g[4]);
                g[2] = spu_fcgt(g[11], g[2]);
                if (g[2]._u32[0] != 0) goto step;        /* the entry is above the limit */
                /* The contact goes to the frame slot, with the id in word 3. */
                g[3] = spu_il(684);
                g[2] = spu_shufb(g[11], g[11], g[7]);
                g[4] = spu_ai(g[1], 32);
                g[3] = spu_a(g[81], g[3]);
                g[5] = pk_read(s, g[82]._u32[0] + 0x70);
                g[7] = spu_cwd(g[1], 12);
                g[2] = spu_fma(g[6], g[2], g[13]);
                pk_write(s, g[1]._u32[0] + 0x20, g[2]);
                g[2] = pk_read(s, g[1]._u32[0] + 0x20);
                g[2] = spu_shufb(g[5], g[2], g[7]);
                pk_write(s, g[1]._u32[0] + 0x20, g[2]);
                g[0] = spu_link(0xAA84);
                PK_CALL(pk_b_011E90(s), 0xAA84);
                /* The response flag of the box decides the removal. */
                g[8] = spu_il(116);
                g[2] = spu_ai(g[8], 13);
                g[3] = pk_read(s, g[82]._u32[0] + g[8]._u32[0]);
                g[2] = spu_rotqby(g[3], g[2]);
                g[2] = spu_ceqbi(g[2], 0);
                g[2] = spu_xsbh(g[2]);
                if (g[2]._u16[0] != 0) goto step;        /* no removal */
                /* Removal: the last record replaces this record, and the count goes down by one. */
                g[85] = spu_ai(g[85], 1);
                g[2] = pk_read(s, g[81]._u32[0] + g[92]._u32[0]);
                g[3] = pk_read(s, g[81]._u32[0] + g[83]._u32[0]);
                g[4] = spu_cwx(g[1], g[92]);
                g[7] = spu_ori(g[2], 0);
                g[2] = spu_rotqby(g[2], g[92]);
                g[3] = spu_rotqby(g[3], g[83]);
                g[2] = spu_ai(g[2], -1);
                g[6] = spu_shli(g[2], 7);
                g[7] = spu_shufb(g[2], g[7], g[4]);
                g[4] = spu_a(g[80], g[3]);
                g[9] = spu_ai(g[4], 116);
                g[11] = spu_cwd(g[4], 96);
                g[5] = spu_a(g[3], g[6]);
                pk_write(s, g[81]._u32[0] + g[92]._u32[0], g[7]);
                g[2] = pk_read(s, g[3]._u32[0] + g[6]._u32[0]);
                g[10] = spu_ai(g[5], 116);
                g[12] = spu_cwx(g[4], g[84]);
                g[13] = spu_cwx(g[4], g[99]);
                g[19] = spu_a(g[10], g[83]);
                g[14] = spu_cwx(g[4], g[100]);
                g[20] = spu_a(g[10], g[92]);
                g[15] = spu_cwd(g[4], 112);
                g[16] = spu_cwx(g[4], g[8]);
                pk_write(s, g[80]._u32[0] + g[3]._u32[0], g[2]);
                g[80] = spu_ai(g[80], -128);
                g[6] = pk_read(s, g[5]._u32[0] + 0x10);
                g[7] = pk_read(s, g[4]._u32[0] + 0x60);
                g[17] = spu_cwx(g[9], g[83]);
                g[18] = spu_cwx(g[9], g[92]);
                pk_write(s, g[4]._u32[0] + 0x10, g[6]);
                g[2] = pk_read(s, g[5]._u32[0] + 0x20);
                pk_write(s, g[4]._u32[0] + 0x20, g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + 0x30);
                pk_write(s, g[4]._u32[0] + 0x30, g[3]);
                g[2] = pk_read(s, g[5]._u32[0] + 0x40);
                pk_write(s, g[4]._u32[0] + 0x40, g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + 0x50);
                pk_write(s, g[4]._u32[0] + 0x50, g[3]);
                g[2] = pk_read(s, g[5]._u32[0] + 0x60);
                g[7] = spu_shufb(g[2], g[7], g[11]);
                pk_write(s, g[4]._u32[0] + 0x60, g[7]);
                g[3] = pk_read(s, g[5]._u32[0] + g[84]._u32[0]);
                g[2] = pk_read(s, g[4]._u32[0] + g[84]._u32[0]);
                g[3] = spu_rotqby(g[3], g[84]);
                g[2] = spu_shufb(g[3], g[2], g[12]);
                pk_write(s, g[4]._u32[0] + g[84]._u32[0], g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + g[99]._u32[0]);
                g[2] = pk_read(s, g[4]._u32[0] + g[99]._u32[0]);
                g[3] = spu_rotqby(g[3], g[99]);
                g[2] = spu_shufb(g[3], g[2], g[13]);
                pk_write(s, g[4]._u32[0] + g[99]._u32[0], g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + g[100]._u32[0]);
                g[2] = pk_read(s, g[4]._u32[0] + g[100]._u32[0]);
                g[3] = spu_rotqby(g[3], g[100]);
                g[2] = spu_shufb(g[3], g[2], g[14]);
                pk_write(s, g[4]._u32[0] + g[100]._u32[0], g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + 0x70);
                g[2] = pk_read(s, g[4]._u32[0] + 0x70);
                g[2] = spu_shufb(g[3], g[2], g[15]);
                pk_write(s, g[4]._u32[0] + 0x70, g[2]);
                g[3] = pk_read(s, g[5]._u32[0] + g[8]._u32[0]);
                g[2] = pk_read(s, g[4]._u32[0] + g[8]._u32[0]);
                g[3] = spu_rotqby(g[3], g[8]);
                g[2] = spu_shufb(g[3], g[2], g[16]);
                pk_write(s, g[4]._u32[0] + g[8]._u32[0], g[2]);
                g[3] = pk_read(s, g[10]._u32[0] + g[83]._u32[0]);
                g[2] = pk_read(s, g[9]._u32[0] + g[83]._u32[0]);
                g[3] = spu_rotqby(g[3], g[19]);
                g[2] = spu_shufb(g[3], g[2], g[17]);
                pk_write(s, g[9]._u32[0] + g[83]._u32[0], g[2]);
                g[5] = pk_read(s, g[10]._u32[0] + g[92]._u32[0]);
                g[2] = pk_read(s, g[9]._u32[0] + g[92]._u32[0]);
                g[5] = spu_rotqby(g[5], g[20]);
                g[2] = spu_shufb(g[5], g[2], g[18]);
                pk_write(s, g[9]._u32[0] + g[92]._u32[0], g[2]);
                g[2] = spu_ceq(g[85], g[86]);
                if (g[2]._u32[0] == 0) continue;         /* the removed record was not the last one */
                { PK_INTR(0x0ABEC); PK_TAIL return pk_b_00ABEC(s); }
            }
        }
    step:
        /* LS 0x0A86C. r2, r3 and r4 of the loop head are in the state at a stop. */
        if (pk_interrupt(s, 0x0A86C) == PK_BAIL) {
            pk_box_park(s, r2, r3, r4, &turn, exit);
            return PK_BAIL;
        }
        g[85] = spu_ai(g[85], 1);
        g[80] = spu_ai(g[80], -128);
        g[2] = spu_ceq(g[85], g[86]);
        if (g[2]._u32[0] != 0) {
            pk_box_park(s, r2, r3, r4, &turn, exit);
            g[2] = spu_ceq(g[85], g[86]);
            PK_INTR(0x0ABEC);
            PK_TAIL return pk_b_00ABEC(s);
        }
        if (pk_interrupt(s, 0x0A87C) == PK_BAIL) {
            pk_box_park(s, r2, r3, r4, &turn, exit);
            g[2] = spu_ceq(g[85], g[86]);
            return PK_BAIL;
        }
    }
}

/* LS 0x0A86C, hand-written: the step. The state holds the values of the lifted code when the
   kernel enters here. */
static pk_status pk_box_step(MotorstormParticleState* s) {
    u128* const g = s->gpr;
    g[85] = spu_ai(g[85], 1);
    g[80] = spu_ai(g[80], -128);
    g[2] = spu_ceq(g[85], g[86]);
    if (g[2]._u32[0] != 0) { PK_INTR(0x0ABEC); PK_TAIL return pk_b_00ABEC(s); }
    PK_INTR(0x0A87C);
    PK_TAIL return pk_box_loop(s);
}

#endif
