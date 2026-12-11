/* Native kernel of the command interpreter of the particle job of SPU image 213 ("spuparticlesystem",
   lifted unit jobmod_556b30b5e654_e12e20). particle_kernel.c is generated from the lifted unit by
   temp/particlekernel/gen_kernel5.py. The kernel runs the lifted function at LS 0x12030 and the
   functions that it reaches as C functions on the SPU registers and the local store: those of
   plain data, or those of a context. It changes both in place and keeps no copy of them. */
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
    u128* gpr;          /* the 128 registers of the SPU */
    uint8_t* ls;        /* the local store, MOTORSTORM_PARTICLE_LS_SIZE bytes; the kernel changes it in place */
    uint32_t pc;        /* the address of the return */
    uint32_t bail_pc;   /* the address that the kernel could not take; 0 when the extent returned */
    const spu_context* ctx; /* the interrupt state of the context, or NULL */
    uint32_t ret;       /* the return address: word 0 of r0 at the entry */
    uint32_t defer;     /* 1: lifted code left the state of an interrupt, so the kernel stops at its next jump target */
    /* NULL, or the resume of a stop inside a call. See vehicle_update.h. */
    int (*resume)(struct MotorstormParticleState* state, uint32_t ret);
} MotorstormParticleState;

/* Returns 1: the code returned to the return address that word 0 of r0 held at the entry. The
   registers, the local store and pc hold the state of the return. Returns 0: the kernel stopped
   before that (bail_pc is set). Each statement before it is complete, and the registers and the
   local store hold the state at the address. Returns 0 also when the code returned to another
   address than the return address of the entry: bail_pc is 0 and pc is that address.

   resume is NULL: each stop comes back here. resume is set: a stop inside a call does not come
   back here, only a stop in the entry function. The caller then goes on in the lifted code at
   bail_pc: pc of the context is bail_pc and g_spu_trampoline_fn is the lifted function of bail_pc
   (or spu_indirect_branch). The lifted code must not run the entry again from its first
   statement. entry is the local store address of a ported function head. */
int motorstorm_particle_kernel(MotorstormParticleState* state, uint32_t entry);

#ifdef __cplusplus
} /* extern "C" */
#endif
