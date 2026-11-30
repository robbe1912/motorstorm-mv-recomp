/* Native leaf for the block function of the mstream DSP compressor (SPU lift image 20
 * mstream_dsp_dbg_compressor, LS base 0x2EF80). The kernel runs the guest words of the
 * extent through the float helpers of the interpreter. The guard accepts only when the local
 * store holds the reviewed bytes, the loop counter bounds the loop, and the stores of the loop
 * cannot reach the extent. */
#ifndef MOTORSTORM_COMPRESSOR_BLOCK_LEAF_H
#define MOTORSTORM_COMPRESSOR_BLOCK_LEAF_H
#include "spu_native_leaf.h"
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Extent in LS. The identity is the FNV-1a-64 fingerprint of the 712 bytes of the extent, the
 * fingerprint function of the runtime. The image is the rebuilt .pic of lift image 20. */
#define COMPRESSOR_BLOCK_BEGIN_PC 0x2F078u
#define COMPRESSOR_BLOCK_END_PC 0x2F340u
#define COMPRESSOR_BLOCK_CODE_FNV1A64 0x27428AB310A9FC48ull
#define COMPRESSOR_BLOCK_EXTENT_SHA256 "64c908a5bb245b5c6a113bd2a8af2ead73ff84a8520e0399caa8049af634aa7f"
#define COMPRESSOR_BLOCK_IMAGE_SHA256 "d12836c68f68a920f151dd45a4e1af1ec91db61d7547a0529d73e57711d0bb25"
enum { COMPRESSOR_BLOCK_REFERENCE = 0, COMPRESSOR_BLOCK_SHADOW = 1, COMPRESSOR_BLOCK_NATIVE = 2 };
/* Returns 1 and fills *plan, or returns 0 and sets *decline to the reason. The mode
 * COMPRESSOR_BLOCK_REFERENCE always declines. COMPRESSOR_BLOCK_SHADOW compares the kernel with
 * the interpreter on copies of the context, then plans the interpreter for the real context.
 * A difference prints NATIVE_COMPRESSOR_BLOCK_DIFF and aborts the process. */
int compressor_block_prepare(const spu_context* c, uint64_t remaining, spu_native_leaf_plan* plan,
                             int mode, const char** decline);
/* Number of kernel executions and of shadow comparisons of the process. */
unsigned long long compressor_block_leaf_calls(void);
unsigned long long compressor_block_leaf_compares(void);
#ifdef __cplusplus
}
#endif
#endif
