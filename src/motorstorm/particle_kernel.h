/* Native kernel of the command interpreter of the particle job of SPU image 213 ("spuparticlesystem",
   lifted unit jobmod_556b30b5e654_e12e20). particle_kernel.c is generated from the lifted unit by
   temp/particlekernel/gen_kernel5.py. The kernel runs the lifted function at LS 0x12030 and the
   functions that it reaches as C functions on plain data: the 128 registers and the local store. */
#pragma once

#include <stdint.h>

#include "spu_context.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The entry: the lifted function at this local store address. */
#define MOTORSTORM_PARTICLE_ENTRY 0x12030u
/* The return addresses of the two call sites of the entry in the lifted unit: brsl at 0x1552C and
   brsl at 0x16554. */
#define MOTORSTORM_PARTICLE_RETURN_A 0x15530u
#define MOTORSTORM_PARTICLE_RETURN_B 0x16558u
/* The local store of the SPU. */
#define MOTORSTORM_PARTICLE_LS_SIZE 0x40000u

typedef struct MotorstormParticleState {
    u128 gpr[128];        /* the 128 registers of the SPU */
    uint8_t* ls;          /* the local store, MOTORSTORM_PARTICLE_LS_SIZE bytes */
    uint32_t pc;          /* the address of the return */
    uint32_t bail_pc;     /* the address that the kernel could not take, or 0 */
    uint8_t* saved;       /* copy of each 4 KB page that a store changes, or NULL */
    uint64_t dirty;       /* bit n: page n of the local store is in saved */
    const spu_context* ctx; /* the interrupt state of the context, or NULL */
    uint32_t ret;         /* the return address: word 0 of r0 at the entry */
} MotorstormParticleState;

/* Returns 1: the code returned to the return address that word 0 of r0 held at the entry. The
   registers, the local store and pc hold the state of the return. Returns 0: the kernel stopped
   before that (bail_pc is set). The pages in saved hold the local store of the entry. entry is
   the local store address of a ported function head. */
int motorstorm_particle_kernel(MotorstormParticleState* state, uint32_t entry);

#ifdef __cplusplus
} /* extern "C" */
#endif
