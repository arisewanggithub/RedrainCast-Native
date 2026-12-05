/* SPDX-License-Identifier: LGPL-2.1-or-later */
#include "resample.h"
#include "libavutil/error.h"
#include "libavutil/version.h"
#include "libswresample/version.h"
#include "redrain_build_identity.h"
#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <string.h>

_Static_assert(offsetof(SwrContext, av_class) == 0, "FFmpeg AVClass prefix must remain first");

const char *redrain_swr_build_identity(void)
{
    return "ffmpeg-7.1.3/F0BF043299DB9E3CAACB435A712FC541FBB07DF613C4B893E8B77E67BAF3ADBE/"
           "redrain-swr-v1/" REDRAIN_SWR_PATCH_SHA256 "/" FFMPEG_CONFIGURATION
           "/compiler=" __VERSION__;
}

int redrain_swr_enable(SwrContext *s)
{
    if (!s || !swr_is_initialized(s) || s->redrain_seen ||
        s->redrain.enabled || s->engine != SWR_ENGINE_SWR || !s->resample ||
        s->in_sample_rate != s->out_sample_rate ||
        s->in_sample_fmt != AV_SAMPLE_FMT_S16 ||
        s->out_sample_fmt != AV_SAMPLE_FMT_S16 ||
        av_channel_layout_compare(&s->in_ch_layout, &s->out_ch_layout) ||
        s->in_ch_layout.nb_channels < 1 || s->in_ch_layout.nb_channels > 2 ||
        s->resample->filter_length <= 1 || s->resample->filter_length > 256 ||
        s->async || s->drop_output ||
        s->dither.method != SWR_DITHER_NONE)
        return AVERROR(EINVAL);
    memset(&s->redrain, 0, sizeof(s->redrain));
    s->redrain.enabled = 1;
    return 0;
}

void redrain_swri_output(ResampleContext *c, int sample_index,
                         int phase, int fraction, int output_index)
{
    RedrainSwrState *p = c->redrain;
    RedrainSwrSupport *r;
    int64_t first, end;
    if (!p || !p->active || p->invalid)
        return;
    if (p->count >= p->capacity || sample_index < 0 ||
        p->source_origin > INT64_MAX - sample_index - c->filter_length) {
        p->invalid = AVERROR(EOVERFLOW);
        return;
    }
    first = p->source_origin + sample_index;
    end = first + c->filter_length;
    r = &p->records[p->count];
    memset(r, 0, sizeof(*r));
    r->output = p->emitted + p->count;
    r->virtual_first = first;
    r->first = first;
    r->last_exclusive = end;
    r->flags = REDRAIN_SWR_ORIGINAL;
    if (first < 0) {
        /* invert_initial_buffer maps virtual -n to original +n. The
         * interval is conservative; reflected edges are never genuine proof. */
        r->first = 0;
        r->last_exclusive = FFMAX(end, -first + 1);
        r->flags = REDRAIN_SWR_REFLECTED;
    }
    if (p->draining)
        r->flags = REDRAIN_SWR_DRAIN;
    if (r->last_exclusive > p->admitted || r->last_exclusive <= r->first) {
        r->last_exclusive = FFMIN(r->last_exclusive, p->admitted);
        r->flags |= REDRAIN_SWR_UNKNOWN;
        r->flags &= ~REDRAIN_SWR_ORIGINAL;
        p->invalid = AVERROR(ENOSYS);
    }
    r->phase = phase;
    r->phase_count = c->phase_count;
    r->fraction = fraction;
    r->denominator = c->src_incr;
    r->increment_div = c->dst_incr_div;
    r->increment_mod = c->dst_incr_mod;
    r->compensation_remaining = c->compensation_distance ?
        c->compensation_distance - output_index : 0;
    r->filter_length = c->filter_length;
    p->count++;
}

int redrain_swr_convert(SwrContext *s, uint8_t * const *out, int out_count,
                        const uint8_t * const *in, int in_count,
                        RedrainSwrSupport *records, int capacity,
                        RedrainSwrBatch *batch)
{
    RedrainSwrState *p;
    int result;
    if (!batch)
        return AVERROR(EINVAL);
    memset(batch, 0, sizeof(*batch));
    batch->abi = REDRAIN_SWR_PROVENANCE_ABI;
    batch->status = AVERROR(EINVAL);
    if (!s || !s->redrain.enabled || !s->resample ||
        in_count < 0 || in_count > REDRAIN_SWR_MAX_INPUT ||
        out_count < 0 || out_count > REDRAIN_SWR_MAX_OUTPUT ||
        s->in_buffer_count < 0 ||
        (int64_t)s->in_buffer_count + in_count > REDRAIN_SWR_MAX_OUTPUT ||
        capacity < out_count || capacity > REDRAIN_SWR_MAX_OUTPUT ||
        (out_count && (!records || !out)) || (!in && in_count))
        return batch->status;
    p = &s->redrain;
    if (p->active || p->invalid || s->drop_output ||
        s->resampler != &swri_resampler ||
        s->resample->src_incr <= 0 || s->resample->dst_incr <= 0 ||
        s->resample->phase_count <= 0 ||
        s->resample->frac < 0 || s->resample->frac >= s->resample->src_incr ||
        s->resample->dst_incr_div < 0 || s->resample->dst_incr_mod < 0 ||
        s->resample->dst_incr_mod >= s->resample->src_incr ||
        s->resample->compensation_distance < 0 ||
        p->admitted > INT64_MAX - in_count ||
        p->emitted > INT64_MAX - out_count ||
        (p->draining && in_count)) {
        batch->status = p->invalid ? p->invalid : AVERROR(EINVAL);
        return batch->status;
    }
    if (in && !in_count && !out_count) {
        s->redrain_seen = 1;
        batch->status = 0;
        batch->first_output = p->emitted;
        batch->admitted = p->admitted;
        return 0;
    }
    p->input_origin = p->admitted;
    p->admitted += in_count;
    p->draining |= !in;
    p->records = records;
    p->capacity = capacity;
    p->count = 0;
    p->active = 1;
    s->resample->redrain = p;
    batch->first_output = p->emitted;
    result = swr_convert(s, out, out_count, in, in_count);
    s->resample->redrain = NULL;
    p->active = 0;
    p->records = NULL;
    if (result < 0)
        p->invalid = result;
    else if (p->count != result)
        p->invalid = AVERROR(ENOSYS);
    batch->status = p->invalid;
    batch->count = p->invalid ? 0 : p->count;
    batch->admitted = p->admitted;
    if (result > 0)
        p->emitted += result;
    return result;
}
