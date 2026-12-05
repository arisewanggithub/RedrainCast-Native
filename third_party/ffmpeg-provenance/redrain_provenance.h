/* SPDX-License-Identifier: LGPL-2.1-or-later */
#ifndef REDRAIN_SWR_PROVENANCE_H
#define REDRAIN_SWR_PROVENANCE_H

#include <stdint.h>
#include "libswresample/swresample.h"

#define REDRAIN_SWR_PROVENANCE_ABI 1
#define REDRAIN_SWR_MAX_INPUT 11520
#define REDRAIN_SWR_MAX_OUTPUT (REDRAIN_SWR_MAX_INPUT + 256)

enum RedrainSwrSupportFlags {
    REDRAIN_SWR_ORIGINAL = 1,
    REDRAIN_SWR_REFLECTED = 2,
    REDRAIN_SWR_DRAIN = 4,
    REDRAIN_SWR_UNKNOWN = 8
};

typedef struct RedrainSwrSupport {
    int64_t output;
    int64_t first;
    int64_t last_exclusive;
    int64_t virtual_first;
    int phase;
    int phase_count;
    int fraction;
    int denominator;
    int increment_div;
    int increment_mod;
    int compensation_remaining;
    int filter_length;
    unsigned flags;
} RedrainSwrSupport;

typedef struct RedrainSwrBatch {
    int abi;
    int status;
    int count;
    int64_t first_output;
    int64_t admitted;
} RedrainSwrBatch;

#ifdef __cplusplus
extern "C" {
#endif

/* Enable once, immediately after swr_init, before admitting any input. */
int redrain_swr_enable(SwrContext *s);
/* PCM return value follows swr_convert. Proof is valid only when batch.status == 0.
 * capacity must cover out_count, even when fewer frames will be emitted.
 * Null input requests drain; a nonnull input with zero frames does not drain.
 * Any untraced conversion permanently invalidates this epoch's provenance. */
int redrain_swr_convert(SwrContext *s, uint8_t * const *out, int out_count,
                        const uint8_t * const *in, int in_count,
                        RedrainSwrSupport *records, int capacity,
                        RedrainSwrBatch *batch);
const char *redrain_swr_build_identity(void);

#ifdef __cplusplus
}
#endif

#endif
