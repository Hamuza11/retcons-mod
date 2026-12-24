#pragma once

#define PSP_AUDIO_NEXT_CHANNEL (-1)
#define PSP_AUDIO_FORMAT_STEREO 0
#define PSP_AUDIO_VOLUME_MAX 0x8000

int sceAudioChReserve(int channel, int sample_count, int format);
int sceAudioChRelease(int channel);
int sceAudioOutputBlocking(int channel, int volume, void *buf);
