#include "audio.h"

#include <pspaudio.h>
#include <pspkernel.h>
#include <pspsdk.h>
#include <pspthreadman.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mem.h"
#include "pak.h"
#include "pmap_format.h"

#define OUT_RATE 44100
#define BLOCK 1024 // samples per channel per output block
#define MAX_VOICES 16
#define MAX_SOUNDS 128
#define HEAR_DIST 1800.0f

// PSN2 (1.18.0): {char name[24]; u32 offset, stored size, samples, flags} per sound, then one
// packed (RPKX/RPKZ) or raw int16 PCM blob per sound. Only the small index stays in RAM; a sound is
// read from the Memory Stick the first time it plays and kept in a small LRU cache. Older PSND
// files still load whole, as before.
typedef struct {
    char name[24];
    uint32_t offset;
    uint32_t size;
    uint32_t samples;
    uint32_t flags;
    short *data;
    uint32_t use;
} SndEntry;

typedef struct {
    char name[24];
    uint32_t first, count, loop;
} OldSndEntry;

typedef struct {
    char name[24];
    uint32_t offset, size, samples, flags;
} SndFileEntry;

#define SND2_MAGIC "PSN2"
#define SND2_VERSION 1
#define SND2_HEADER 32
#define SND2_ENTRY_SIZE 40
#define SND2_MAX_SAMPLES (32u * 1024u * 1024u)
#define SOUND_CACHE_LOW (1024u * 1024u)
#define SOUND_CACHE_HIGH (2u * 1024u * 1024u)

#define MASTER_GAIN 192   // /256: headroom, since every sound is normalised to full scale
#define LIMIT 30000.0f    // the limiter keeps the mix under this instead of clipping
#define ATTACK 0.5f       // per sample: how fast the limiter turns down (about 2 samples)
#define RELEASE 0.00015f  // per sample: how fast it comes back (about a quarter of a second)
#define FADE_LEN 256      // samples (6 ms) to fade out a sound that's cut off, so it doesn't click

typedef struct {
    const short *data;
    uint32_t len;
    uint32_t idx;  // current sample
    uint32_t frac; // and the fraction past it, 0..65535
    uint32_t step; // 16.16 samples per output sample
    int vol_l, vol_r; // 0..256
    int loop;
    int active;
    int serial;
    int sound; // which sound name (first entry of its variants)
    int chan;  // > 0: a channel like CHAN_WEAPON in Source, one sound at a time
    int fade;  // > 0: fading out, samples left
} Voice;

#define MAX_SAME 3 // copies of one sound at once: rapid fire reuses the oldest

static void *g_file;      // old whole-file PSND (kept in RAM)
static SndEntry *g_sounds; // runtime index (old and PSN2)
static int g_num_sounds;
static char g_snd_path[96];
static int g_psnd2;       // PSN2: sound PCM is read from the card when first played
static uint32_t g_cache_bytes, g_use_seq;
static uint32_t g_rate = 22050;

static Voice g_voices[MAX_VOICES];
static int g_serial = 1;
static SceUID g_sema = -1;
static SceUID g_thread = -1;
static int g_channel = -1;
static volatile int g_run;
static short __attribute__((aligned(64))) g_out[2][BLOCK * 2];

static vec3 g_listener;
static float g_listener_yaw;

// Voice chat streams: written by the game thread, read by the mixer
#define STREAMS 4
#define STREAM_LEN 8192   // samples (0.74 s at 11025 Hz); a power of two
#define STREAM_PREBUF 2048 // starts playing once 0.19 s is waiting
#define STREAM_STEP 16384 // 11025 / 44100 in 16.16
#define STREAM_VOL 300    // /256: speech a bit over the game
static short g_stream[STREAMS][STREAM_LEN];
static volatile uint32_t g_stream_w[STREAMS], g_stream_r[STREAMS];
static uint32_t g_stream_frac[STREAMS];
static volatile int g_stream_on[STREAMS];

void audio_stream_push(int s, const short *pcm, int n) {
    if (s < 0 || s >= STREAMS) return;
    uint32_t w = g_stream_w[s];
    if (w + (uint32_t)n - g_stream_r[s] > STREAM_LEN) return; // too far behind: drop it rather than garble
    for (int i = 0; i < n; i++) g_stream[s][(w + (uint32_t)i) & (STREAM_LEN - 1)] = pcm[i];
    g_stream_w[s] = w + (uint32_t)n;
}

int audio_stream_active(int s) {
    return s >= 0 && s < STREAMS && g_stream_on[s];
}

static void mix_streams(int *mix) {
    for (int s = 0; s < STREAMS; s++) {
        uint32_t avail = g_stream_w[s] - g_stream_r[s];
        if (!g_stream_on[s]) {
            if (avail < STREAM_PREBUF) continue;
            g_stream_on[s] = 1;
        }
        uint32_t r = g_stream_r[s], frac = g_stream_frac[s];
        for (int i = 0; i < BLOCK; i++) {
            if (r == g_stream_w[s]) {
                g_stream_on[s] = 0; // ran dry: wait for the next words to build up again
                break;
            }
            int a = g_stream[s][r & (STREAM_LEN - 1)];
            int b = (r + 1 != g_stream_w[s]) ? g_stream[s][(r + 1) & (STREAM_LEN - 1)] : a;
            int v = ((a + (((b - a) * (int)frac) >> 16)) * STREAM_VOL) >> 8;
            mix[i * 2] += v;
            mix[i * 2 + 1] += v;
            frac += STREAM_STEP;
            r += frac >> 16;
            frac &= 0xFFFF;
        }
        g_stream_frac[s] = frac;
        g_stream_r[s] = r;
    }
}

static int mixer_thread(SceSize args, void *argp) {
    int buf = 0;
    static int mix[BLOCK * 2];
    float gain = 1.0f; // limiter
    pspSdkDisableFPUExceptions(); // per thread: see main()
    while (g_run) {
        memset(mix, 0, sizeof(mix));
        sceKernelWaitSema(g_sema, 1, 0);
        for (int v = 0; v < MAX_VOICES; v++) {
            Voice *vc = &g_voices[v];
            if (!vc->active) continue;
            for (int i = 0; i < BLOCK; i++) {
                if (vc->idx >= vc->len) {
                    if (vc->loop) {
                        vc->idx -= vc->len;
                    } else {
                        vc->active = 0;
                        break;
                    }
                }
                // Linear interpolation between neighbouring samples (sounds may be stored at a lower rate)
                uint32_t nx = vc->idx + 1;
                if (nx >= vc->len) nx = vc->loop ? 0 : vc->idx;
                int a = vc->data[vc->idx], b = vc->data[nx];
                int s = a + (((b - a) * (int)vc->frac) >> 16);
                if (vc->fade > 0) {
                    s = s * vc->fade / FADE_LEN;
                    if (--vc->fade == 0) {
                        vc->active = 0;
                        break;
                    }
                }
                mix[i * 2] += (s * vc->vol_l) >> 8;
                mix[i * 2 + 1] += (s * vc->vol_r) >> 8;
                vc->frac += vc->step;
                vc->idx += vc->frac >> 16;
                vc->frac &= 0xFFFF;
            }
        }
        sceKernelSignalSema(g_sema, 1);
        mix_streams(mix);

        // Master volume, then a limiter that follows the mix sample by sample: when overlapping
        // sounds get too loud it turns them down within a couple of samples and brings the level
        // back gradually, so there are no clicks from sudden volume steps and nothing hard-clips.
        short *out = g_out[buf];
        for (int i = 0; i < BLOCK; i++) {
            int l = (mix[i * 2] * MASTER_GAIN) >> 8, r = (mix[i * 2 + 1] * MASTER_GAIN) >> 8;
            int al = l < 0 ? -l : l, ar = r < 0 ? -r : r;
            float a = (float)(al > ar ? al : ar);
            float want = a > LIMIT ? LIMIT / a : 1.0f;
            if (want < gain) {
                gain += (want - gain) * ATTACK;
            } else {
                gain += (1.0f - gain) * RELEASE;
            }
            int g = (int)(gain * 65536.0f);
            l = (int)(((long long)l * g) >> 16);
            r = (int)(((long long)r * g) >> 16);
            out[i * 2] = (short)(l > 32767 ? 32767 : (l < -32768 ? -32768 : l));
            out[i * 2 + 1] = (short)(r > 32767 ? 32767 : (r < -32768 ? -32768 : r));
        }
        sceAudioOutputBlocking(g_channel, PSP_AUDIO_VOLUME_MAX, out);
        buf ^= 1;
    }
    return 0;
}

static uint32_t rd32(const unsigned char *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void sound_data_free(void) {
    if (g_sounds) {
        if (g_psnd2) {
            for (int i = 0; i < g_num_sounds; i++) free(g_sounds[i].data);
        }
        free(g_sounds);
        g_sounds = NULL;
    }
    free(g_file);
    g_file = NULL;
    g_num_sounds = 0;
    g_psnd2 = 0;
    g_cache_bytes = g_use_seq = 0;
    g_snd_path[0] = 0;
}

static int audio_start(void) {
    g_channel = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, BLOCK, PSP_AUDIO_FORMAT_STEREO);
    if (g_channel < 0) return -4;
    g_sema = sceKernelCreateSema("mix", 0, 1, 1, NULL);
    if (g_sema < 0) {
        sceAudioChRelease(g_channel);
        g_channel = -1;
        return -5;
    }
    g_run = 1;
    g_thread = sceKernelCreateThread("mixer", mixer_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    if (g_thread >= 0) sceKernelStartThread(g_thread, 0, NULL);
    return 0;
}

// PSN2: the file holds only a small index in RAM; each sound's PCM stays packed on the card.
static int audio_load_psn2(const char *path, const unsigned char *hdr) {
    if (rd32(hdr + 4) != SND2_VERSION) return -2;
    uint32_t count = rd32(hdr + 8), rate = rd32(hdr + 12), entries = rd32(hdr + 16);
    if (count == 0 || count > 65535 || rate == 0 || entries < SND2_HEADER) return -2;
    if (count > 0x7FFFFFFFu / SND2_ENTRY_SIZE) return -2;
    uint32_t table_bytes = count * SND2_ENTRY_SIZE;
    SndFileEntry *recs = malloc(table_bytes);
    SndEntry *es = calloc(count, sizeof(*es));
    if (!recs || !es) {
        free(recs);
        free(es);
        return -1;
    }
    if (pak_read_range(path, entries, recs, table_bytes) < 0) {
        free(recs);
        free(es);
        return -2;
    }
    for (uint32_t i = 0; i < count; i++) {
        // A sound with no samples is kept as a silent entry: older packs could have empty sounds too.
        if (recs[i].samples > SND2_MAX_SAMPLES || (recs[i].samples > 0 && recs[i].size == 0)) {
            free(recs);
            free(es);
            return -2;
        }
        memcpy(es[i].name, recs[i].name, sizeof(es[i].name));
        es[i].name[sizeof(es[i].name) - 1] = 0;
        es[i].offset = recs[i].offset;
        es[i].size = recs[i].size;
        es[i].samples = recs[i].samples;
        es[i].flags = recs[i].flags;
    }
    free(recs);
    g_sounds = es;
    g_num_sounds = (int)count;
    g_rate = rate;
    g_psnd2 = 1;
    snprintf(g_snd_path, sizeof(g_snd_path), "%s", path);
    return 0;
}

int audio_init(void) {
    const char *hi = "data/sounds.psnd", *lo = "data/sounds.low.psnd";
    const char *path = mem_tier() == MEM_TIER_HIGH ? hi : lo;
    if (!pak_file_exists(path)) path = path == hi ? lo : hi;
    unsigned char hdr[SND2_HEADER];
    if (pak_read_range(path, 0, hdr, sizeof(hdr)) == 0 && memcmp(hdr, SND2_MAGIC, 4) == 0) {
        int r = audio_load_psn2(path, hdr);
        if (r < 0) return r;
        r = audio_start();
        if (r < 0) sound_data_free();
        return r;
    }
    // Older PSND: whole file in RAM, as before.
    unsigned int size;
    g_file = pak_read_file(path, &size);
    if (!g_file) return -1;
    const PmapHeader *h = g_file;
    if (memcmp(h->magic, "PSND", 4) != 0) {
        sound_data_free();
        return -2;
    }
    const PmapSection *s = pak_find(g_file, PMAP_SECTION_ID('S', 'N', 'D', 'S'));
    const PmapSection *p = pak_find(g_file, PMAP_SECTION_ID('P', 'C', 'M', ' '));
    const PmapSection *r = pak_find(g_file, PMAP_SECTION_ID('R', 'A', 'T', 'E'));
    if (!s || !p || s->count == 0 || s->count > 65535 || s->size < s->count * sizeof(OldSndEntry)) {
        sound_data_free();
        return -3;
    }
    SndEntry *es = calloc(s->count, sizeof(*es));
    if (!es) {
        sound_data_free();
        return -1;
    }
    const OldSndEntry *old = (const OldSndEntry *)((const char *)g_file + s->offset);
    const char *pcm_base = (const char *)g_file + p->offset;
    for (uint32_t i = 0; i < s->count; i++) {
        uint64_t first = old[i].first, samples = old[i].count;
        if (first > p->size / 2u || samples > p->size / 2u - first) {
            free(es);
            sound_data_free();
            return -2;
        }
        memcpy(es[i].name, old[i].name, sizeof(es[i].name));
        es[i].name[sizeof(es[i].name) - 1] = 0;
        es[i].samples = old[i].count;
        es[i].flags = old[i].loop;
        es[i].data = (short *)(pcm_base + first * 2u);
    }
    g_sounds = es;
    g_num_sounds = (int)s->count;
    if (r && r->size >= sizeof(uint32_t)) g_rate = *(const uint32_t *)((const char *)g_file + r->offset);
    int started = audio_start();
    if (started < 0) sound_data_free();
    return started;
}

void audio_shutdown(void) {
    if (g_thread >= 0) {
        g_run = 0;
        if (g_sema >= 0) sceKernelSignalSema(g_sema, 1); // wake the mixer so it can see g_run == 0
        sceKernelWaitThreadEnd(g_thread, NULL);
        sceKernelDeleteThread(g_thread);
        g_thread = -1;
    }
    if (g_channel >= 0) sceAudioChRelease(g_channel);
    g_channel = -1;
    if (g_sema >= 0) sceKernelDeleteSema(g_sema);
    g_sema = -1;
    sound_data_free();
}

int snd_find(const char *name) {
    for (int i = 0; i < g_num_sounds; i++) {
        if (strncmp(g_sounds[i].name, name, sizeof(g_sounds[i].name)) == 0) return i;
    }
    return -1;
}

// Fade a voice out over a few milliseconds instead of cutting it (which clicks)
static void fade_out(Voice *vc) {
    if (vc->active && vc->fade == 0) vc->fade = FADE_LEN;
}

static uint32_t sound_cache_budget(void) {
    return mem_tier() == MEM_TIER_HIGH ? SOUND_CACHE_HIGH : SOUND_CACHE_LOW;
}

static void sound_touch(SndEntry *e) {
    e->use = ++g_use_seq;
    if (g_use_seq == 0) { // counter wrapped: start again from 1
        for (int i = 0; i < g_num_sounds; i++) g_sounds[i].use = 0;
        e->use = g_use_seq = 1;
    }
}

static int sound_voice_uses(const short *data) {
    for (int i = 0; i < MAX_VOICES; i++) {
        if (g_voices[i].active && g_voices[i].data == data) return 1;
    }
    return 0;
}

// Free the least recently used sounds that no voice is playing, until the new one fits.
static void sound_cache_evict(uint32_t need) {
    uint32_t budget = sound_cache_budget();
    while ((uint64_t)g_cache_bytes + need > budget) {
        int pick = -1;
        uint32_t oldest = 0;
        for (int i = 0; i < g_num_sounds; i++) {
            SndEntry *e = &g_sounds[i];
            if (!e->data || sound_voice_uses(e->data)) continue;
            if (pick < 0 || e->use < oldest) {
                pick = i;
                oldest = e->use;
            }
        }
        if (pick < 0) break; // all loaded sounds are playing: keep them
        SndEntry *e = &g_sounds[pick];
        free(e->data);
        e->data = NULL;
        uint32_t bytes = e->samples * 2u;
        g_cache_bytes = g_cache_bytes > bytes ? g_cache_bytes - bytes : 0;
    }
}

// Free all cached PCM before a map loads, so the map gets the RAM. Any sound still playing keeps
// its blob; the rest load again from the card when next played.
void audio_cache_clear(void) {
    if (!g_psnd2 || g_sema < 0) return;
    sceKernelWaitSema(g_sema, 1, 0);
    sound_cache_evict(0xFFFFFFFFu);
    sceKernelSignalSema(g_sema, 1);
}

static short *sound_load_blob(const SndEntry *e) {
    if (e->samples == 0 || e->samples > SND2_MAX_SAMPLES) return NULL;
    unsigned int raw_size = 0;
    void *p = pak_read_range_unpacked(g_snd_path, e->offset, e->size, &raw_size);
    if (!p) return NULL;
    if (raw_size != e->samples * 2u) {
        free(p);
        return NULL;
    }
    return (short *)p;
}

static int start_voice(int id, float vol, float pan, int loop, int chan) {
    if (id < 0 || id >= g_num_sounds || g_channel < 0 || vol <= 0.01f) return -1;
    // Pick a random variant among consecutive entries with the same name
    int n = 1;
    while (id + n < g_num_sounds && strcmp(g_sounds[id + n].name, g_sounds[id].name) == 0) n++;
    SndEntry *e = &g_sounds[id + (n > 1 ? rand() % n : 0)];
    if (e->samples == 0) return -1;

    if (vol > 1.0f) vol = 1.0f;
    if (pan < -1.0f) pan = -1.0f;
    if (pan > 1.0f) pan = 1.0f;
    short *fresh = NULL;
    if (g_psnd2 && !e->data) {
        fresh = sound_load_blob(e); // do card I/O before taking the mixer lock
        if (!fresh) return -1;
    }
    sceKernelWaitSema(g_sema, 1, 0);
    short *pcm = e->data;
    if (g_psnd2) {
        if (!pcm && fresh) {
            sound_cache_evict(e->samples * 2u);
            e->data = fresh;
            g_cache_bytes += e->samples * 2u;
            pcm = fresh;
            fresh = NULL;
        } else if (pcm && fresh) {
            free(fresh);
            fresh = NULL;
        }
        if (!pcm) {
            sceKernelSignalSema(g_sema, 1);
            return -1;
        }
    }
    // A channel plays one sound at a time, like Source's CHAN_WEAPON: the next shot replaces the last.
    // Otherwise a sound already playing MAX_SAME times loses its oldest copy.
    int same = 0, oldest = -1;
    for (int i = 0; i < MAX_VOICES; i++) {
        Voice *v = &g_voices[i];
        if (!v->active || v->fade || v->loop) continue;
        if (chan > 0 && v->chan == chan) {
            fade_out(v);
        } else if (v->sound == id) {
            same++;
            if (oldest < 0 || v->serial < g_voices[oldest].serial) oldest = i;
        }
    }
    if (same >= MAX_SAME) fade_out(&g_voices[oldest]);
    // A free voice, else the quietest one (fading voices count as silent)
    int best = -1;
    for (int i = 0; i < MAX_VOICES && best < 0; i++) {
        if (!g_voices[i].active) best = i;
    }
    if (best < 0) {
        int best_vol = 1 << 30;
        best = 0;
        for (int i = 0; i < MAX_VOICES; i++) {
            const Voice *v = &g_voices[i];
            int vv = v->fade ? (v->vol_l + v->vol_r) * v->fade / FADE_LEN : v->vol_l + v->vol_r;
            if (!v->loop && vv < best_vol) {
                best_vol = vv;
                best = i;
            }
        }
    }
    Voice *vc = &g_voices[best];
    vc->data = pcm;
    vc->len = e->samples;
    vc->idx = 0;
    vc->frac = 0;
    // Bits 8-11 of the flags: the sound is stored at the pack's rate divided by 2^that (voices)
    vc->step = (uint32_t)(((uint64_t)(g_rate >> ((e->flags >> 8) & 15)) << 16) / OUT_RATE);
    vc->vol_l = (int)(vol * 256.0f * (pan > 0.0f ? 1.0f - pan * 0.8f : 1.0f));
    vc->vol_r = (int)(vol * 256.0f * (pan < 0.0f ? 1.0f + pan * 0.8f : 1.0f));
    vc->loop = loop || (e->flags & 1);
    vc->serial = g_serial++;
    vc->sound = id;
    vc->chan = chan;
    vc->fade = 0;
    vc->active = 1;
    sound_touch(e);
    int handle = best | (vc->serial << 8);
    sceKernelSignalSema(g_sema, 1);
    return handle;
}

int snd_play(int id, float vol, float pan) {
    return start_voice(id, vol, pan, 0, 0);
}

int snd_play_chan(int id, float vol, int chan) {
    return start_voice(id, vol, 0.0f, 0, chan);
}

int snd_loop(int id, float vol) {
    return start_voice(id, vol, 0.0f, 1, 0);
}

void snd_stop(int handle) {
    if (handle < 0) return;
    int v = handle & 0xFF;
    if (v >= MAX_VOICES) return;
    sceKernelWaitSema(g_sema, 1, 0);
    if (g_voices[v].active && g_voices[v].serial == (handle >> 8)) fade_out(&g_voices[v]);
    sceKernelSignalSema(g_sema, 1);
}

void snd_set_listener(vec3 pos, float yaw_deg) {
    g_listener = pos;
    g_listener_yaw = yaw_deg;
}

int snd_play_at(int id, vec3 pos, float vol) {
    vec3 d = v3_sub(pos, g_listener);
    float dist = v3_len(d);
    float att = 1.0f - dist / HEAR_DIST;
    if (att <= 0.0f) return -1;
    float yaw = g_listener_yaw * (3.14159265f / 180.0f);
    vec3 right = v3(sinf(yaw), -cosf(yaw), 0.0f);
    float pan = dist > 1.0f ? v3_dot(d, right) / dist : 0.0f;
    return start_voice(id, vol * att * att, pan, 0, 0);
}
