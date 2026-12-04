#include <libavcodec/avcodec.h>
#include <libavutil/hwcontext.h>
#include <libavutil/samplefmt.h>
#include <libswresample/swresample.h>

#include <errno.h>
#include <stdio.h>
#include <string.h>

static int drain_encoder(AVCodecContext *encoder, AVCodecContext *decoder,
                         AVPacket *packet, AVFrame *decoded, int *packets, int *frames) {
    int result;
    while ((result = avcodec_receive_packet(encoder, packet)) >= 0) {
        ++*packets;
        result = avcodec_send_packet(decoder, packet);
        av_packet_unref(packet);
        if (result < 0) {
            return result;
        }
        while ((result = avcodec_receive_frame(decoder, decoded)) >= 0) {
            ++*frames;
            av_frame_unref(decoded);
        }
        if (result != AVERROR(EAGAIN) && result != AVERROR_EOF) {
            return result;
        }
    }
    return result == AVERROR(EAGAIN) || result == AVERROR_EOF ? 0 : result;
}

static int smoke_audio_encoder(const char *encoder_name, const char *decoder_name) {
    const AVCodec *encoder_codec = avcodec_find_encoder_by_name(encoder_name);
    const AVCodec *decoder_codec = avcodec_find_decoder_by_name(decoder_name);
    AVCodecContext *encoder = NULL;
    AVCodecContext *decoder = NULL;
    AVCodecParameters *parameters = NULL;
    AVFrame *input = NULL;
    AVFrame *decoded = NULL;
    AVPacket *packet = NULL;
    int result = -1;
    int packets = 0;
    int frames = 0;
    int decode_result;

    if (!encoder_codec || !decoder_codec || !encoder_codec->sample_fmts) {
        goto done;
    }
    encoder = avcodec_alloc_context3(encoder_codec);
    decoder = avcodec_alloc_context3(decoder_codec);
    parameters = avcodec_parameters_alloc();
    input = av_frame_alloc();
    decoded = av_frame_alloc();
    packet = av_packet_alloc();
    if (!encoder || !decoder || !parameters || !input || !decoded || !packet) {
        goto done;
    }
    encoder->sample_rate = 48000;
    encoder->time_base = (AVRational){1, 48000};
    encoder->sample_fmt = encoder_codec->sample_fmts[0];
    encoder->bit_rate = 128000;
    encoder->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
    av_channel_layout_default(&encoder->ch_layout, 2);
    if (avcodec_open2(encoder, encoder_codec, NULL) < 0 ||
        encoder->frame_size <= 0 ||
        avcodec_parameters_from_context(parameters, encoder) < 0 ||
        avcodec_parameters_to_context(decoder, parameters) < 0 ||
        avcodec_open2(decoder, decoder_codec, NULL) < 0) {
        goto done;
    }
    input->format = encoder->sample_fmt;
    input->sample_rate = encoder->sample_rate;
    input->nb_samples = encoder->frame_size;
    if (av_channel_layout_copy(&input->ch_layout, &encoder->ch_layout) < 0 ||
        av_frame_get_buffer(input, 0) < 0) {
        goto done;
    }
    for (int i = 0; i < 4; ++i) {
        if (av_frame_make_writable(input) < 0 ||
            av_samples_set_silence(input->extended_data, 0, input->nb_samples,
                                   input->ch_layout.nb_channels, input->format) < 0) {
            goto done;
        }
        input->pts = (int64_t)i * input->nb_samples;
        if (avcodec_send_frame(encoder, input) < 0 ||
            drain_encoder(encoder, decoder, packet, decoded, &packets, &frames) < 0) {
            goto done;
        }
    }
    if (avcodec_send_frame(encoder, NULL) < 0 ||
        drain_encoder(encoder, decoder, packet, decoded, &packets, &frames) < 0 ||
        avcodec_send_packet(decoder, NULL) < 0) {
        goto done;
    }
    while ((decode_result = avcodec_receive_frame(decoder, decoded)) >= 0) {
        ++frames;
        av_frame_unref(decoded);
    }
    if (decode_result == AVERROR_EOF && packets > 0 && frames > 0) {
        result = 0;
    }
done:
    if (result != 0) {
        fprintf(stderr, "Audio encode/decode smoke failed: %s\n", encoder_name);
    }
    av_packet_free(&packet);
    av_frame_free(&decoded);
    av_frame_free(&input);
    avcodec_parameters_free(&parameters);
    avcodec_free_context(&decoder);
    avcodec_free_context(&encoder);
    return result;
}

static int has_d3d11va(const AVCodec *codec) {
    for (int i = 0;; ++i) {
        const AVCodecHWConfig *config = avcodec_get_hw_config(codec, i);
        if (!config) {
            return 0;
        }
        if (config->device_type == AV_HWDEVICE_TYPE_D3D11VA &&
            (config->methods & AV_CODEC_HW_CONFIG_METHOD_HW_DEVICE_CTX)) {
            return 1;
        }
    }
}

int main(void) {
    const char *names[] = {"h264", "hevc", "aac", "opus"};
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
        const AVCodec *codec = avcodec_find_decoder_by_name(names[i]);
        if (!codec) {
            fprintf(stderr, "Missing decoder: %s\n", names[i]);
            return 1;
        }
        if (smoke_audio_encoder("aac", "aac") != 0 ||
            smoke_audio_encoder("libopus", "opus") != 0) {
            return 1;
        }
        if (i < 2 && !has_d3d11va(codec)) {
            fprintf(stderr, "Missing D3D11VA configuration: %s\n", names[i]);
            return 1;
        }
    }
    SwrContext *resampler = swr_alloc();
    if (!resampler) {
        fputs("Unable to allocate swresample context\n", stderr);
        return 1;
    }
    swr_free(&resampler);
    if ((avcodec_version() >> 16) != 61 ||
        (avutil_version() >> 16) != 59 ||
        (swresample_version() >> 16) != 5) {
        fputs("Unexpected FFmpeg ABI version\n", stderr);
        return 1;
    }
    puts("Minimal FFmpeg codec smoke test passed.");
    return 0;
}
