#ifndef MOTORSTORM_NATIVE_HAVOK_SYNC_API_H
#define MOTORSTORM_NATIVE_HAVOK_SYNC_API_H

#include <cstdint>

struct ppu_context {
    std::uint64_t gpr[32];
    std::uint64_t lr;
    std::uint64_t ctr;
    std::uint32_t cr;
    std::uint32_t reserve_addr;
    std::uint64_t reserve_value;
};

union spu_reg128 {
    std::uint32_t _u32[4];
    std::uint8_t _u8[16];
};

struct spu_context {
    spu_reg128 gpr[128];
    std::uint8_t* ls;
    std::uint32_t pc;
    std::uint32_t status;
    std::uint32_t host_depth;
};

#define SPU_LS_SIZE 0x40000u
#define SPU_LS_MASK 0x3FFFFu
#define SPU_STATUS_STOPPED_BY_STOP 0x00000002u
#define SPU_STATUS_STOPPED_BY_HALT 0x00000004u

#define SPU_RET(ctx) do { \
    (ctx)->pc = (ctx)->gpr[0]._u32[0]; \
    return; \
} while (0)

#ifdef __cplusplus
extern "C" {
#endif

extern std::uint8_t* vm_base;
extern std::uint32_t ppu_vm_size;

std::uint32_t vm_read32(std::uint32_t ea);
void spu_lockline_lock(void);
void spu_lockline_unlock(void);
int spu_coh_is_reserved(std::uint32_t ea);
void spu_coh_notify_write(std::uint32_t ea);

#ifdef __cplusplus
}
#endif

#endif
