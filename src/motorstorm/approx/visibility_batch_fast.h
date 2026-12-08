#ifndef MOTORSTORM_APPROX_VISIBILITY_BATCH_FAST_H
#define MOTORSTORM_APPROX_VISIBILITY_BATCH_FAST_H

#include "../visibility_batch.h"

#ifdef __cplusplus
extern "C" {
#endif

// Classify the debug-US visibility batch using direct host IEEE-754 float and
// SSE2/FMA arithmetic. Not bit-identical to the exact SPU classifier.
// Keeps the same layout validation, LS output layout, counters, and publish
// contract as motorstorm_us_visibility_classify.
int motorstorm_approx_us_visibility_classify(uint8_t* ls, unsigned count, uint32_t output_high,
                                             MotorstormVisibilityPublish publish,
                                             void* publication);

#ifdef __cplusplus
}
#endif

#endif
