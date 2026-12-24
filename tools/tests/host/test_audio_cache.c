// Host test for the PSN2 sound index and LRU cache in psp/src/audio.c.
// It includes audio.c with SDK/pak stubs, so it can check cache bytes, active-voice pinning and
// audio_cache_clear() without a PSP.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <psptypes.h>
#include <pspaudio.h>
#include <pspkernel.h>
#include <pspsdk.h>
#include <pspthreadman.h>

#include "mem.h"
#include "pak.h"
#include "pmap_format.h"
#include "vec.h"

#define MAX_FREED 128
static void *g_freed[MAX_FREED];
static int g_nfreed;
static void libc_free_keep(void *p) {
    free(p);
}
static void q_free_impl(void *p) {
    if (p && g_nfreed < MAX_FREED) g_freed[g_nfreed++] = p;
    libc_free_keep(p);
}

#define free q_free_impl
#include "audio.c"
#undef free

static int g_fail;
#define CHECK(cond, msg)                                                               \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL line %d: %s\n", __LINE__, msg);                   \
            g_fail = 1;                                                                \
        }                                                                              \
    } while (0)

static int freed_contains(void *p) {
    for (int i = 0; i < g_nfreed; i++) {
        if (g_freed[i] == p) return 1;
    }
    return 0;
}
static void clear_freed(void) {
    g_nfreed = 0;
}

// --- Synthetic PSN2 pack: raw PCM blobs, kept in memory --------------------------------------------
static unsigned char g_pack[4096];
static unsigned int g_pack_len;
static unsigned int g_blob_ofs[3], g_blob_size[3], g_blob_samples[3];
static int g_reads[3];
static int g_wait_sema, g_sig_sema;

static void put32(unsigned char *p, uint32_t v) {
    p[0] = (unsigned char)v;
    p[1] = (unsigned char)(v >> 8);
    p[2] = (unsigned char)(v >> 16);
    p[3] = (unsigned char)(v >> 24);
}

static void build_pack(void) {
    const unsigned int count = 3, rate = 22050;
    const unsigned int entries = SND2_HEADER;
    unsigned int data_ofs = (entries + count * SND2_ENTRY_SIZE + 15u) & ~15u;
    memset(g_pack, 0, sizeof(g_pack));
    memcpy(g_pack, SND2_MAGIC, 4);
    put32(g_pack + 4, SND2_VERSION);
    put32(g_pack + 8, count);
    put32(g_pack + 12, rate);
    put32(g_pack + 16, entries);
    put32(g_pack + 20, data_ofs);
    static const char *const names[3] = {"cache_a", "cache_b", "empty"};
    static const unsigned int samples[3] = {64, 128, 0};
    unsigned int ofs = data_ofs;
    for (int i = 0; i < 3; i++) {
        g_blob_samples[i] = samples[i];
        g_blob_size[i] = samples[i] * 2u;
        g_blob_ofs[i] = ofs;
        unsigned char *e = g_pack + entries + i * SND2_ENTRY_SIZE;
        snprintf((char *)e, 23, "%s", names[i]);
        put32(e + 24, ofs);
        put32(e + 28, g_blob_size[i]);
        put32(e + 32, samples[i]);
        put32(e + 36, 0);
        for (unsigned int k = 0; k < g_blob_size[i]; k++) g_pack[ofs + k] = (unsigned char)(0x11 * (i + 1) + (k & 15));
        ofs = (ofs + g_blob_size[i] + 15u) & ~15u;
    }
    g_pack_len = ofs;
}

static int path_ok(const char *path) {
    return strcmp(path, "data/sounds.low.psnd") == 0;
}

MemTier mem_tier(void) {
    return MEM_TIER_LOW;
}

int pak_file_exists(const char *path) {
    return path_ok(path);
}

int pak_read_range(const char *path, unsigned int offset, void *dst, unsigned int size) {
    if (!path_ok(path) || offset > g_pack_len || size > g_pack_len - offset) return -1;
    if (size) memcpy(dst, g_pack + offset, size);
    return 0;
}

void *pak_read_range_unpacked(const char *path, unsigned int offset, unsigned int size, unsigned int *raw_size) {
    if (!path_ok(path)) return NULL;
    int id = -1;
    for (int i = 0; i < 3; i++) {
        if (g_blob_ofs[i] == offset && g_blob_size[i] == size) id = i;
    }
    if (id < 0) return NULL;
    g_reads[id]++;
    void *p = malloc(size ? size : 1);
    if (!p) return NULL;
    if (size) memcpy(p, g_pack + offset, size);
    *raw_size = size;
    return p;
}

void *pak_read_file(const char *path, unsigned int *size_out) {
    (void)path;
    if (size_out) *size_out = 0;
    return NULL;
}

const PmapSection *pak_find(const void *file, uint32_t id) {
    (void)file;
    (void)id;
    return NULL;
}

const char *pak_last_error(void) {
    return "";
}

SceUID sceKernelCreateSema(const char *name, int attr, int init, int max, void *opt) {
    (void)name;
    (void)attr;
    (void)init;
    (void)max;
    (void)opt;
    return 7;
}
int sceKernelDeleteSema(SceUID sema) {
    (void)sema;
    return 0;
}
int sceKernelWaitSema(SceUID sema, int signal, unsigned int *timeout) {
    (void)sema;
    (void)signal;
    (void)timeout;
    g_wait_sema++;
    return 0;
}
int sceKernelSignalSema(SceUID sema, int signal) {
    (void)sema;
    (void)signal;
    g_sig_sema++;
    return 0;
}
SceUID sceKernelCreateThread(const char *name, SceKernelThreadEntry entry, int prio, int stack_size,
                             unsigned int attr, void *opt) {
    (void)name;
    (void)entry;
    (void)prio;
    (void)stack_size;
    (void)attr;
    (void)opt;
    return -1; // no mixer thread on the host: voices stay as snd_play() left them
}
int sceKernelStartThread(SceUID thid, unsigned int arglen, void *argp) {
    (void)thid;
    (void)arglen;
    (void)argp;
    return 0;
}
int sceKernelWaitThreadEnd(SceUID thid, unsigned int *timeout) {
    (void)thid;
    (void)timeout;
    return 0;
}
int sceKernelDeleteThread(SceUID thid) {
    (void)thid;
    return 0;
}
int sceAudioChReserve(int channel, int sample_count, int format) {
    (void)channel;
    (void)sample_count;
    (void)format;
    return 0;
}
int sceAudioChRelease(int channel) {
    (void)channel;
    return 0;
}
int sceAudioOutputBlocking(int channel, int volume, void *buf) {
    (void)channel;
    (void)volume;
    (void)buf;
    return 0;
}
void pspSdkDisableFPUExceptions(void) {
}

static void finish_voice_for(const short *data) {
    for (int i = 0; i < MAX_VOICES; i++) {
        if (g_voices[i].active && g_voices[i].data == data) g_voices[i].active = 0;
    }
}

static int voice_active_for(const short *data) {
    for (int i = 0; i < MAX_VOICES; i++) {
        if (g_voices[i].active && g_voices[i].data == data) return 1;
    }
    return 0;
}

int main(void) {
    build_pack();
    memset(g_reads, 0, sizeof(g_reads));
    clear_freed();

    int r = audio_init();
    CHECK(r == 0, "audio_init accepts a PSN2 pack with an empty sound");
    CHECK(g_psnd2 == 1 && g_num_sounds == 3, "PSN2 index loaded");
    CHECK(g_cache_bytes == 0, "audio_init keeps only the index in RAM");
    CHECK(g_reads[0] == 0 && g_reads[1] == 0 && g_reads[2] == 0, "no PCM read at init");
    CHECK(g_sounds[0].data == NULL && g_sounds[1].data == NULL && g_sounds[2].data == NULL,
          "sound blobs start unloaded");
    clear_freed();

    int ia = snd_find("cache_a"), ib = snd_find("cache_b"), ie = snd_find("empty");
    CHECK(ia == 0 && ib == 1 && ie == 2, "snd_find");

    CHECK(snd_play(ia, 1.0f, 0.0f) >= 0, "play cache_a");
    short *a = g_sounds[ia].data;
    CHECK(a && g_cache_bytes == g_blob_size[ia], "cache_a loaded into the cache");
    CHECK(g_reads[ia] == 1, "cache_a read once");

    CHECK(snd_play(ib, 1.0f, 0.0f) >= 0, "play cache_b");
    short *b = g_sounds[ib].data;
    CHECK(b && a != b && g_cache_bytes == g_blob_size[ia] + g_blob_size[ib], "both sounds cached");
    CHECK(g_reads[ib] == 1, "cache_b read once");

    CHECK(snd_play(ie, 1.0f, 0.0f) == -1, "empty sound does not play");
    CHECK(g_cache_bytes == g_blob_size[ia] + g_blob_size[ib] && g_reads[2] == 0,
          "empty sound reads no PCM");

    // Finish cache_a, keep cache_b playing, then clear: only the idle sound is freed.
    finish_voice_for(a);
    CHECK(!voice_active_for(a) && voice_active_for(b), "test voices set up");
    clear_freed();
    int waits = g_wait_sema, sigs = g_sig_sema;
    audio_cache_clear();
    CHECK(g_wait_sema == waits + 1 && g_sig_sema == sigs + 1, "cache clear takes the mixer lock");
    CHECK(g_sounds[ia].data == NULL && freed_contains(a), "cache clear frees idle sound");
    CHECK(g_sounds[ib].data == b && !freed_contains(b), "cache clear keeps the active sound");
    CHECK(g_cache_bytes == g_blob_size[ib], "cache bytes after partial clear");
    CHECK(voice_active_for(b), "active voice keeps its PCM");
    CHECK(g_reads[ia] == 1 && g_reads[ib] == 1, "cache clear reads nothing");

    // It loads again from the card when next played.
    CHECK(snd_play(ia, 1.0f, 0.0f) >= 0, "reload cache_a after clear");
    short *a2 = g_sounds[ia].data;
    CHECK(a2 && g_reads[ia] == 2, "cache_a read again after clear");
    CHECK(g_cache_bytes == g_blob_size[ia] + g_blob_size[ib], "cache bytes after reload");
    CHECK(a2 != b && voice_active_for(a2), "reloaded sound has its own voice");

    // With no sound playing, clear drops everything.
    for (int i = 0; i < MAX_VOICES; i++) g_voices[i].active = 0;
    clear_freed();
    audio_cache_clear();
    CHECK(g_cache_bytes == 0 && g_sounds[ia].data == NULL && g_sounds[ib].data == NULL,
          "cache clear empties the cache");
    CHECK(freed_contains(a2) && freed_contains(b), "cache clear frees all idle blobs");
    CHECK(g_sounds[ie].data == NULL, "empty sound stays unloaded");

    clear_freed();
    audio_cache_clear();
    CHECK(g_cache_bytes == 0 && g_nfreed == 0, "second cache clear frees nothing");

    // Shutdown frees any cached blob and the index.
    CHECK(snd_play(ia, 1.0f, 0.0f) >= 0, "play before shutdown");
    short *a3 = g_sounds[ia].data;
    clear_freed();
    audio_shutdown();
    CHECK(g_sounds == NULL && g_num_sounds == 0 && g_psnd2 == 0, "shutdown clears the index");
    CHECK(g_cache_bytes == 0 && freed_contains(a3), "shutdown frees cached PCM");
    audio_cache_clear(); // must be harmless after shutdown
    if (g_fail) return 1;
    printf("PASS  audio cache clear (PSN2 index, LRU clear, active pinning)\n");
    return 0;
}
