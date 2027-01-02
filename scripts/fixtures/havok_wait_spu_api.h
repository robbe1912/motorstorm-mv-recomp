#pragma once
/* Authored stand-in for the parts of spu_context.h that src/motorstorm/havok_wait_spu.cpp reads.
 * The file contains no guest code. scripts/check_havok_wait.py copies it to its work folder. */
#include <cstdint>
struct spu_register { std::uint32_t _u32[4]; };
struct spu_context { spu_register gpr[128]; std::uint8_t ls[0x40000]; };
