/* Profile write of a --pgo-generate build (#386, #388).
 *
 * The profile runtime of clang writes the raw profile in an exit hook. The
 * launcher ends a run with TerminateProcess, so that hook never runs and the
 * run leaves an empty file. The frame clock of the game calls
 * pgo_profile_flush() while the guest runs, so the last write holds the
 * counters of the complete run up to one period before the end.
 *
 * src/lto_pgo.cmake defines MOTORSTORM_PGO_GENERATE together with the
 * instrumentation option of a generate build. clang-cl 17 defines no macro
 * of its own for the instrumentation (__LLVM_INSTR_PROFILE_GENERATE and
 * __has_feature(coverage_mapping) are both absent). An ordinary build keeps
 * no reference to the profile runtime. */
#ifndef MOTORSTORM_PGO_PROFILE_FLUSH_H
#define MOTORSTORM_PGO_PROFILE_FLUSH_H

/* Seconds of the guest between two writes of the raw profile. */
#define PGO_PROFILE_FLUSH_SECONDS 10

#if defined(MOTORSTORM_PGO_GENERATE) && MOTORSTORM_PGO_GENERATE
#ifdef __cplusplus
extern "C" {
#endif
/* C linkage: src/main.cpp is C++. The profile runtime defines the C symbol;
 * a C++ declaration makes the link fail on the mangled name. */
extern int __llvm_profile_write_file(void);
#ifdef __cplusplus
}
#endif
#endif

/* Returns 1 when a generate build wrote its raw profile, else 0. The function
 * of the profile runtime is safe to call while the other threads of the
 * process run. An ordinary build returns 0. */
static inline int pgo_profile_flush(void)
{
#if defined(MOTORSTORM_PGO_GENERATE) && MOTORSTORM_PGO_GENERATE
    return __llvm_profile_write_file() == 0;
#else
    return 0;
#endif
}

#endif
