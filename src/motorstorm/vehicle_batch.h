#pragma once
/* Shadow verification and direct host execution helpers for the vehicle SPU batch
   (VehicleSystemBase::ProcessAllVehiclesSPU and WaitForCompletionSPU). */
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MOTORSTORM_VEHICLE_IMAGE_BASE = 0x04000u,
    MOTORSTORM_VEHICLE_IMAGE_END = 0x21400u,
    MOTORSTORM_VEHICLE_IMAGE_SIZE = 0x1D400u,
    MOTORSTORM_VEHICLE_BYTES = 0x1E20u,
    MOTORSTORM_VEHICLE_JOB_BYTES = 0x50u,
    MOTORSTORM_VEHICLE_XFORM_BYTES = 0x40u,
    MOTORSTORM_VEHICLE_MAX_JOBS = 16u,
    MOTORSTORM_VEHICLE_SPU_VT_WHEEL = 0x21118u,
    MOTORSTORM_VEHICLE_SPU_VT_ENGINE = 0x20FC8u,
    MOTORSTORM_VEHICLE_SPU_VT_COMPONENT = 0x20F68u,
    MOTORSTORM_VEHICLE_MAX_SAVED_WORDS = 32u
};

/* Static image-219 LS slice and initial SPU ABI registers captured from the first
   verified SPU entry into spu_func_00011FE0. */
typedef struct MotorstormVehicleTemplate {
    uint32_t r1;
    uint32_t vehicle_ls;
    uint32_t xform_ls;
    uint32_t r5;
    uint8_t image[MOTORSTORM_VEHICLE_IMAGE_SIZE];
} MotorstormVehicleTemplate;

/* One saved pre-patch big-endian 32-bit word inside the 0x1E20-byte Vehicle buffer. */
typedef struct MotorstormVehicleSavedWord {
    uint32_t offset;
    uint32_t value;
} MotorstormVehicleSavedWord;

typedef struct MotorstormVehicleSavedWords {
    uint32_t count;
    MotorstormVehicleSavedWord words[MOTORSTORM_VEHICLE_MAX_SAVED_WORDS];
} MotorstormVehicleSavedWords;

/* Counters reported on the periodic [vehicle-batch] stderr line. */
typedef struct MotorstormVehicleBatchStats {
    uint64_t batches;
    uint64_t jobs;
    uint64_t mask1;
    uint64_t mask7;
    uint64_t other;
    uint64_t ok;
    uint64_t mismatch;
    uint64_t bails;
    uint64_t fallbacks;
    uint64_t direct_batches;
    uint64_t direct_jobs;
    double mask1_us;
    double mask7_us;
} MotorstormVehicleBatchStats;

/* Returns the captured image-219 LS template once available, or NULL before capture. */
const MotorstormVehicleTemplate* motorstorm_vehicle_update_template(void);

/* Mirrors spu_func_0000EB80 on the 0x1E20-byte Vehicle at ls + vehicle_ls: saves
   every original big-endian word into saved (when non-NULL), writes the 9 SPU
   vtables, and patches internal pointers (+0xEF0, +0xF58, and component link
   pointers) to LS addresses relative to vehicle_ls. Returns 1 on success, or 0
   when counts or indices are out of range. */
int motorstorm_vehicle_patch_spu_vtables(uint8_t* ls, uint32_t vehicle_ls,
                                         MotorstormVehicleSavedWords* saved);

/* Restores every pre-SPU big-endian word saved by motorstorm_vehicle_patch_spu_vtables
   into the 0x1E20-byte Vehicle buffer. */
void motorstorm_vehicle_restore_ppu_words(uint8_t* vehicle_bytes,
                                          const MotorstormVehicleSavedWords* saved);

/* Writes the internal pointers of the 0x1E20-byte Vehicle at vehicle_ea as
   Vehicle::patchVTable (func_0089F3E4) does in the original wait: the engine
   pointer (+0xEF0), the engine link (+0xF58) and the component links. They come
   from the address and from the kinds and indices in the vehicle, so a vehicle
   whose pointers were not set before the batch has them after it. */
void motorstorm_vehicle_patch_ppu_pointers(uint8_t* vehicle_bytes, uint32_t vehicle_ea);

/* Reads the current batch verification and direct counters (used by checks and fixtures). */
void motorstorm_vehicle_batch_stats(MotorstormVehicleBatchStats* out);

#ifdef __cplusplus
}
#endif
