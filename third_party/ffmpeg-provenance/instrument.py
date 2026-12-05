# SPDX-License-Identifier: LGPL-2.1-or-later
"""Apply bounded output-support hooks only to the exact bundled FFmpeg sources."""
import hashlib
import pathlib
import shutil
import sys

ROOT = pathlib.Path(sys.argv[1]) / "libswresample"
HERE = pathlib.Path(__file__).resolve().parent
HASHES = {
    "resample.c": "58a342e68ad69945ff8d496b4d11a7471063d198ea287f09bb03fb0f368c61ec",
    "resample.h": "0000d8e4eb1fc63e389f5351d2c33c723f2427e8aeb5d9485704be7ce0c8e375",
    "resample_template.c": "f11125dc316119cc5a7ab9654c07cc816885f92f848378e3e3401a1332ec9d42",
    "swresample.c": "160d55af438c5232de2912eb43f0cb643898ddd93ae63ccfda49ddf2b2613aec",
    "swresample_internal.h": "c4d7842c85a997ece1d5f804a5c5fa5bb5b15ba2e6c12d3e32d57bb6601f0b09",
}
sources = {}
for name, expected in HASHES.items():
    raw = (ROOT / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise SystemExit(f"Unmodified pinned FFmpeg input required: {name}")
    sources[name] = raw.decode("utf-8")


def replace(name, old, new, count=1):
    text = sources[name]
    if text.count(old) != count:
        raise SystemExit(f"Unexpected pinned boundary: {name}: {old!r}")
    sources[name] = text.replace(old, new)


replace("swresample.c", '#include "swresample_internal.h"',
        '#include "swresample_internal.h"\n#include "resample.h"')
replace("swresample_internal.h", "struct SwrContext {",
        '#include "redrain_provenance_internal.h"\n\nstruct SwrContext {')
replace("swresample_internal.h", "    /* TODO: callbacks for ASM optimizations */",
        "    RedrainSwrState redrain;\n    int redrain_seen;\n\n"
        "    /* TODO: callbacks for ASM optimizations */")
replace("resample.h", "    } dsp;\n} ResampleContext;",
        "    } dsp;\n    RedrainSwrState *redrain;\n} ResampleContext;")
replace("resample_template.c", "        frac  += c->dst_incr_mod;",
        "        if (update_ctx && c->redrain)\n"
        "            redrain_swri_output(c, sample_index, index, frac, dst_index);\n\n"
        "        frac  += c->dst_incr_mod;")
replace("resample_template.c", "        frac += c->dst_incr_mod;",
        "        if (update_ctx && c->redrain)\n"
        "            redrain_swri_output(c, sample_index, index, frac, dst_index);\n\n"
        "        frac += c->dst_incr_mod;")
replace("swresample.c", "    int ret_sum=0;",
        "    int64_t redrain_in = s->redrain.input_origin;\n"
        "    int ret_sum=0;")
replace("swresample.c", "    border = s->resampler->invert_initial_buffer",
        "    if (s->redrain.active && s->resample->index < 0)\n"
        "        s->redrain.buffer_origin = -s->resample->filter_length;\n\n"
        "    border = s->resampler->invert_initial_buffer")
replace("swresample.c", "        in_count -= border;",
        "        in_count -= border;\n        redrain_in += border;")
replace("swresample.c",
        "            ret= s->resampler->multiple_resample(s->resample, &out, out_count, &tmp,",
        "            if (s->redrain.active)\n"
        "                s->redrain.source_origin = s->redrain.buffer_origin + s->in_buffer_index;\n"
        "            ret= s->resampler->multiple_resample(s->resample, &out, out_count, &tmp,")
replace("swresample.c", "                in_count += s->in_buffer_count;",
        "                redrain_in -= s->in_buffer_count;\n"
        "                in_count += s->in_buffer_count;")
replace("swresample.c",
        "            ret= s->resampler->multiple_resample(s->resample, &out, out_count, &in,",
        "            if (s->redrain.active)\n"
        "                s->redrain.source_origin = redrain_in;\n"
        "            ret= s->resampler->multiple_resample(s->resample, &out, out_count, &in,")
replace("swresample.c", "            in_count -= consumed;",
        "            in_count -= consumed;\n            redrain_in += consumed;")
replace("swresample.c", "\n            copy(&s->in_buffer, &tmp, s->in_buffer_count);",
        "\n            copy(&s->in_buffer, &tmp, s->in_buffer_count);\n"
        "            if (s->redrain.active)\n"
        "                s->redrain.buffer_origin += s->in_buffer_index;", count=1)
replace("swresample.c", "            copy(&tmp, &in, /*in_*/count);",
        "            if (s->redrain.active) {\n"
        "                if (!s->in_buffer_count)\n"
        "                    s->redrain.buffer_origin = redrain_in - s->in_buffer_index;\n"
        "                else if (s->redrain.buffer_origin + s->in_buffer_index + s->in_buffer_count != redrain_in)\n"
        "                    s->redrain.invalid = AVERROR(EINVAL);\n"
        "            }\n"
        "            copy(&tmp, &in, /*in_*/count);")
replace("swresample.c", "            in_count -= count;",
        "            in_count -= count;\n            redrain_in += count;")
replace("swresample.c", "    if (!swr_is_initialized(s)) {",
        "    s->redrain_seen = 1;\n"
        "    if (s->redrain.enabled && !s->redrain.active)\n"
        "        s->redrain.invalid = AVERROR(EINVAL);\n\n"
        "    if (!swr_is_initialized(s)) {")
replace("swresample.c", "static void clear_context(SwrContext *s){",
        "static void clear_context(SwrContext *s){\n"
        "    if (s->redrain.enabled)\n"
        "        s->redrain.invalid = AVERROR(EINVAL);")
sources["swresample.c"] += '\n#include "redrain_provenance.c"\n'

for name, text in sources.items():
    (ROOT / name).write_bytes(text.encode("utf-8"))
for name in ("redrain_provenance.h", "redrain_provenance_internal.h", "redrain_provenance.c"):
    shutil.copyfile(HERE / name, ROOT / name)
digest = hashlib.sha256()
for name in ("instrument.py", "redrain_provenance.h", "redrain_provenance_internal.h", "redrain_provenance.c"):
    digest.update(name.encode("ascii"))
    digest.update((HERE / name).read_bytes())
(ROOT / "redrain_build_identity.h").write_text(
    f'#define REDRAIN_SWR_PATCH_SHA256 "{digest.hexdigest()}"\n', encoding="ascii"
)
print("Instrumented exact FFmpeg 7.1.3 FIR/FIFO boundaries (redrain-swr-v1)")
