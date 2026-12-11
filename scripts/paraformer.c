#include <stdint.h>
#include <stdio.h>

#include "c-api.h"

enum { SAMPLE_RATE = 16000, CHUNK = 1600 };

static void decode_ready(const SherpaOnnxOnlineRecognizer *recognizer,
                         const SherpaOnnxOnlineStream *stream) {
    while (SherpaOnnxIsOnlineStreamReady(recognizer, stream)) {
        SherpaOnnxDecodeOnlineStream(recognizer, stream);
    }
}

int main(int argc, char **argv) {
    if (argc != 5) {
        fputs("usage: paraformer ENCODER DECODER TOKENS VAD < audio.s16le\n", stderr);
        return 1;
    }

    const SherpaOnnxOnlineRecognizerConfig config = {
        .feat_config = {.sample_rate = SAMPLE_RATE, .feature_dim = 80},
        .model_config = {
            .paraformer = {.encoder = argv[1], .decoder = argv[2]},
            .tokens = argv[3], .num_threads = 2, .provider = "cpu",
        },
        .decoding_method = "greedy_search",
    };
    const SherpaOnnxVadModelConfig vad_config = {
        .silero_vad = {
            .model = argv[4], .threshold = 0.5f, .min_silence_duration = 0.25f,
            .min_speech_duration = 0.15f, .window_size = 512, .max_speech_duration = 20.0f,
        },
        .sample_rate = SAMPLE_RATE, .num_threads = 1, .provider = "cpu",
    };
    const SherpaOnnxOnlineRecognizer *recognizer = SherpaOnnxCreateOnlineRecognizer(&config);
    if (!recognizer) {
        return 2;
    }

    const SherpaOnnxOnlineStream *stream = SherpaOnnxCreateOnlineStream(recognizer);
    const SherpaOnnxVoiceActivityDetector *vad = SherpaOnnxCreateVoiceActivityDetector(&vad_config, 25.0f);
    int status = 2;
    if (stream && vad) {
        int16_t pcm[CHUNK];
        float samples[CHUNK];
        size_t count;
        while ((count = fread(pcm, sizeof(pcm[0]), CHUNK, stdin)) != 0) {
            for (size_t i = 0; i != count; ++i) {
                samples[i] = pcm[i] / 32768.0f;
            }
            SherpaOnnxVoiceActivityDetectorAcceptWaveform(vad, samples, (int32_t)count);
            SherpaOnnxOnlineStreamAcceptWaveform(stream, SAMPLE_RATE, samples, (int32_t)count);
            decode_ready(recognizer, stream);
        }
        if (!ferror(stdin)) {
            SherpaOnnxVoiceActivityDetectorFlush(vad);
            if (!SherpaOnnxVoiceActivityDetectorEmpty(vad)) {
                const float tail[4800] = {0};
                SherpaOnnxOnlineStreamAcceptWaveform(stream, SAMPLE_RATE, tail, 4800);
                SherpaOnnxOnlineStreamInputFinished(stream);
                SherpaOnnxOnlineStreamSetOption(stream, "is_final", "1");
                decode_ready(recognizer, stream);
                const SherpaOnnxOnlineRecognizerResult *result = SherpaOnnxGetOnlineStreamResult(recognizer, stream);
                if (result) {
                    puts(result->text);
                    SherpaOnnxDestroyOnlineRecognizerResult(result);
                }
            }
            status = 0;
        }
    }

    if (vad) SherpaOnnxDestroyVoiceActivityDetector(vad);
    if (stream) SherpaOnnxDestroyOnlineStream(stream);
    SherpaOnnxDestroyOnlineRecognizer(recognizer);
    return status;
}
