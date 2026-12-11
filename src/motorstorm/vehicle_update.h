#pragma once
/* Native kernel for the vehicle update of SPU image 219 (spuvehicle): the extent from
   MOTORSTORM_VEHICLE_ENTRY (the SPU build of evo::vehicle::Vehicle::update) to its return
   address. The kernel works on the SPU registers and the local store: those of plain data, or
   those of a context. It changes both in place and keeps no copy of them. */
#include "spu_context.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MOTORSTORM_VEHICLE_LS_SIZE = 0x40000,
    MOTORSTORM_VEHICLE_ENTRY = 0x11fe0,
    MOTORSTORM_VEHICLE_RETURN = 0x20ce0
};

typedef struct MotorstormVehicleState {
    u128* gpr;           /* the 128 SPU registers; word 0 of a register is the preferred slot */
    uint8_t* ls;         /* local store, MOTORSTORM_VEHICLE_LS_SIZE bytes; the kernel changes it in place */
    uint32_t pc;         /* word 0 of the register of the return that ran last */
    uint32_t bail_pc;    /* address that the kernel could not take; 0 when the extent returned */
    const spu_context* ctx; /* NULL, or the context of gpr and ls: the kernel tests its interrupt state at jump targets */
    uint32_t defer;      /* 1: lifted code left the state of an interrupt, so the kernel stops at its next jump target */
    /* NULL, or the resume of a stop inside a call. The kernel calls resume(state, ret), where ret
       is the return address of the call. resume runs the lifted code from bail_pc. It returns 1
       when that code came back at ret. The kernel then goes on after the call. */
    int (*resume)(struct MotorstormVehicleState* state, uint32_t ret);
} MotorstormVehicleState;

/* Runs the extent from MOTORSTORM_VEHICLE_ENTRY to its return address MOTORSTORM_VEHICLE_RETURN.
   Returns 1 when the extent returned there: gpr, ls and pc hold the state of the return.
   Returns 0 when the kernel stopped before that: a function that is not ported, an address that
   it does not hold, or a waiting interrupt at a jump target. bail_pc is then the address. Each
   statement before it is complete, and gpr and ls hold the state at the address. Returns 0 also
   when the extent returned to another address: bail_pc is 0 and pc is that address.

   resume is NULL: each stop comes back here. The local store then holds the changes of the run.
   resume is set: a stop inside a call does not come back here. Only a stop in the entry function
   does. The caller goes on in the lifted code there: it sets pc of the context to bail_pc and
   g_spu_trampoline_fn to the lifted function of bail_pc (or spu_indirect_branch). That is the
   state of the lifted path at the end of the block before the jump. The lifted code must not run
   the entry again from its first statement: the kernel changed the local store. */
int motorstorm_vehicle_update(MotorstormVehicleState* state);

#ifdef __cplusplus
}
#endif
