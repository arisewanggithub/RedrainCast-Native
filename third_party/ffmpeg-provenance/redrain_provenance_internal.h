/* SPDX-License-Identifier: LGPL-2.1-or-later */
#ifndef REDRAIN_SWR_PROVENANCE_INTERNAL_H
#define REDRAIN_SWR_PROVENANCE_INTERNAL_H

#include "redrain_provenance.h"

typedef struct RedrainSwrState {
    int enabled;
    int active;
    int invalid;
    int draining;
    int count;
    int capacity;
    int64_t admitted;
    int64_t emitted;
    int64_t input_origin;
    int64_t buffer_origin;
    int64_t source_origin;
    RedrainSwrSupport *records;
} RedrainSwrState;

struct ResampleContext;
void redrain_swri_output(struct ResampleContext *c, int sample_index,
                         int phase, int fraction, int output_index);

#endif
