// Host test for VRAM texture packing in psp/src/map.c.
// Includes map.c and calls its static cache_textures_in_vram() on a synthetic map. A fixed mapping
// stands in for the PSP's uncached VRAM alias, with a guard page just past 2 MB.
#define _GNU_SOURCE
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

#include <psptypes.h>
#include <pspge.h>
#include <pspgu.h>
#include <pspgum.h>
#include <pspiofilemgr.h>
#include <pspkernel.h>

#include "gfx.h"
#include "map.h"
#include "mem.h"
#include "pak.h"
#include "pmap_format.h"

#include "map.c"

static unsigned int g_vram_free;
unsigned int gfx_vram_free_offset(void) {
    return g_vram_free;
}
void *sceGeEdramGetAddr(void) {
    return (void *)(uintptr_t)0x40000000u; // bit 30 is already set, so the uncached alias is the same block
}

static int g_fail;
#define CHECK(cond, msg)                                                               \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL line %d: %s\n", __LINE__, msg);                   \
            g_fail = 1;                                                                \
        }                                                                              \
    } while (0)

#define VRAM_BASE 0x40000000u
static unsigned char *vram_ptr(unsigned int ofs) {
    return (unsigned char *)(uintptr_t)(VRAM_BASE + ofs);
}

#define MAX_TEX 4
#define MAX_LVL 1024
static PmapTexture g_tx[MAX_TEX];
static unsigned char g_clut[MAX_TEX][1024];
static unsigned char g_lvl[MAX_TEX][PMAP_MAX_TEX_LEVELS][MAX_LVL];
static unsigned int g_lvl_size[MAX_TEX][PMAP_MAX_TEX_LEVELS];
static PmapBatch g_batches[8];
static int g_ntex;

static unsigned int align16(unsigned int v) {
    return (v + 15u) & ~15u;
}

static unsigned int level_size(int t, int l) {
    unsigned int w = (unsigned int)(g_tx[t].width >> l);
    unsigned int h = (unsigned int)(g_tx[t].height >> l);
    return w * h;
}

static unsigned int tex_span(int t) {
    unsigned int need = 1024;
    for (int l = 0; l < g_tx[t].levels; l++) need += align16(level_size(t, l));
    return need;
}

static void init_tex(int t, int w, int h, int levels, unsigned char tag) {
    PmapTexture *tx = &g_tx[t];
    memset(tx, 0, sizeof(*tx));
    tx->width = (uint16_t)w;
    tx->height = (uint16_t)h;
    tx->levels = (uint8_t)levels;
    for (int k = 0; k < 1024; k++) g_clut[t][k] = (unsigned char)(tag + (k & 31));
    for (int l = 0; l < levels; l++) {
        unsigned int sz = level_size(t, l);
        g_lvl_size[t][l] = sz;
        for (unsigned int k = 0; k < sz; k++) g_lvl[t][l][k] = (unsigned char)(tag * 3 + l * 7 + (k & 15));
    }
}

static void setup_map(Map *m, int ntex, const int *batch_tex, const int *batch_indices, int nbatches) {
    memset(m, 0, sizeof(*m));
    memset(g_batches, 0, sizeof(g_batches));
    for (int i = 0; i < nbatches; i++) {
        g_batches[i].tex = (uint16_t)batch_tex[i];
        g_batches[i].num_indices = (uint32_t)batch_indices[i];
    }
    m->num_textures = ntex;
    m->textures = g_tx;
    m->num_batches = nbatches;
    m->batches = g_batches;
    m->texref = calloc((size_t)ntex, sizeof(TexRef));
    for (int t = 0; t < ntex; t++) {
        m->texref[t].clut = g_clut[t];
        for (int l = 0; l < g_tx[t].levels; l++) m->texref[t].level[l] = g_lvl[t][l];
    }
}

static void fill_vram(unsigned char v) {
    memset(vram_ptr(0), v, GFX_VRAM_SIZE);
}

static void check_clut_copied(const Map *m, int t, unsigned int ofs) {
    CHECK((uintptr_t)m->texref[t].clut == (uintptr_t)(VRAM_BASE + ofs), "CLUT VRAM address");
    CHECK(memcmp(vram_ptr(ofs), g_clut[t], 1024) == 0, "CLUT bytes copied to VRAM");
}

// Checks one level copy and that the 16-byte padding after a short level kept its sentinel.
static unsigned int check_levels_copied(const Map *m, int t, unsigned int ofs) {
    for (int l = 0; l < g_tx[t].levels; l++) {
        unsigned int sz = g_lvl_size[t][l];
        unsigned int padded = align16(sz);
        CHECK((uintptr_t)m->texref[t].level[l] == (uintptr_t)(VRAM_BASE + ofs), "level VRAM address");
        CHECK(memcmp(vram_ptr(ofs), g_lvl[t][l], sz) == 0, "level bytes copied to VRAM");
        for (unsigned int p = sz; p < padded; p++) {
            if (vram_ptr(ofs)[p] != 0xEE) {
                fprintf(stderr, "  FAIL line %d: level %d padding at %u overwritten\n", __LINE__, l, p);
                g_fail = 1;
                break;
            }
        }
        ofs += padded;
    }
    return ofs;
}

static int check_tex_copied(const Map *m, int t, unsigned int clut_ofs) {
    check_clut_copied(m, t, clut_ofs);
    unsigned int ofs = check_levels_copied(m, t, clut_ofs + 1024);
    CHECK(ofs == clut_ofs + tex_span(t), "texture span matches copied bytes");
    return ofs;
}

static void init_vram_mapping(void) {
    void *want = (void *)(uintptr_t)VRAM_BASE;
    size_t len = GFX_VRAM_SIZE + 4096;
    void *got = mmap(want, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
    if (got == MAP_FAILED) {
        fprintf(stderr, "  FAIL could not map test VRAM at %p\n", want);
        exit(2);
    }
    if (mprotect(vram_ptr(GFX_VRAM_SIZE), 4096, PROT_NONE) != 0) {
        fprintf(stderr, "  FAIL could not protect test VRAM guard page\n");
        exit(2);
    }
}

int main(void) {
    init_vram_mapping();

    // 1. Unaligned free offset, busiest-first order, padded mip levels, exact addresses.
    init_tex(0, 32, 32, 5, 1);
    init_tex(1, 16, 16, 5, 2);
    init_tex(2, 8, 8, 4, 3);
    CHECK(tex_span(0) == 2400 && tex_span(1) == 1392 && tex_span(2) == 1136, "padded texture spans");
    Map m;
    int bt[3] = {0, 1, 2}, bi[3] = {50, 100, 10};
    setup_map(&m, 3, bt, bi, 3);
    fill_vram(0xEE);
    g_vram_free = 0x1001; // rounds up to 0x1010

    cache_textures_in_vram(&m);
    CHECK(m.vram_textures == 3, "all three textures fit");
    CHECK(m.vram_bytes == 2400 + 1392 + 1136, "vram_bytes counts CLUTs and padded levels");
    unsigned int ofs = 0x1010;
    // Order: texture 1 (100 indices), texture 0 (50), texture 2 (10).
    CHECK((uintptr_t)m.texref[1].clut == (uintptr_t)(VRAM_BASE + ofs), "busiest texture goes first");
    ofs = (unsigned int)check_tex_copied(&m, 1, ofs);
    CHECK(ofs == 0x1580, "first texture ends at 0x1580");
    CHECK((uintptr_t)m.texref[0].clut == (uintptr_t)(VRAM_BASE + ofs), "second texture follows");
    ofs = (unsigned int)check_tex_copied(&m, 0, ofs);
    CHECK(ofs == 0x1EE0, "second texture ends at 0x1EE0");
    CHECK((uintptr_t)m.texref[2].clut == (uintptr_t)(VRAM_BASE + ofs), "third texture follows");
    ofs = (unsigned int)check_tex_copied(&m, 2, ofs);
    CHECK(ofs == 0x2350, "third texture ends at 0x2350");
    free(m.texref);

    // 2. A texture that does not fit is skipped and a smaller one fills the gap.
    init_tex(0, 16, 16, 5, 4);
    init_tex(1, 16, 16, 5, 5);
    init_tex(2, 1, 1, 1, 6);
    CHECK(tex_span(0) == 1392 && tex_span(1) == 1392 && tex_span(2) == 1040, "skip-test spans");
    int bt2[3] = {0, 1, 2}, bi2[3] = {100, 50, 10};
    setup_map(&m, 3, bt2, bi2, 3);
    fill_vram(0xEE);
    g_vram_free = GFX_VRAM_SIZE - 2500; // aligned start leaves 2496 bytes
    const void *medium_before = m.texref[1].clut;
    cache_textures_in_vram(&m);
    CHECK(m.vram_textures == 2 && m.vram_bytes == 1392 + 1040, "fits big then small, skips medium");
    unsigned int start = align16(GFX_VRAM_SIZE - 2500);
    CHECK(start == GFX_VRAM_SIZE - 2496, "test alignment");
    CHECK((uintptr_t)m.texref[0].clut == (uintptr_t)(VRAM_BASE + start), "big texture placed");
    ofs = (unsigned int)check_tex_copied(&m, 0, start);
    CHECK(m.texref[1].clut == medium_before, "texture that did not fit stays in RAM");
    CHECK((uintptr_t)m.texref[2].clut == (uintptr_t)(VRAM_BASE + ofs), "small texture placed after big");
    check_tex_copied(&m, 2, ofs);
    CHECK(ofs + tex_span(2) == start + 1392 + 1040 && ofs + tex_span(2) == GFX_VRAM_SIZE - 64,
          "small texture ends 64 bytes before the VRAM limit");
    free(m.texref);

    // 3. Exact fit uses the padded span; padded span that only just misses is skipped.
    init_tex(0, 16, 16, 5, 7);
    int bt3[1] = {0}, bi3[1] = {10};
    setup_map(&m, 1, bt3, bi3, 1);
    fill_vram(0xEE);
    g_vram_free = GFX_VRAM_SIZE - 1392;
    cache_textures_in_vram(&m);
    CHECK(m.vram_textures == 1 && m.vram_bytes == 1392, "exact padded fit");
    check_tex_copied(&m, 0, GFX_VRAM_SIZE - 1392);
    free(m.texref);

    setup_map(&m, 1, bt3, bi3, 1);
    fill_vram(0xEE);
    g_vram_free = GFX_VRAM_SIZE - 1380; // 1376 aligned: above the unpadded need (1365), below 1392
    const void *clut_before = m.texref[0].clut;
    cache_textures_in_vram(&m);
    CHECK(m.vram_textures == 0 && m.vram_bytes == 0, "padded span does not fit, so texture is skipped");
    CHECK(m.texref[0].clut == clut_before, "skipped exact-fit texture stays in RAM");
    free(m.texref);

    // 4. Free offset past the end of VRAM is refused without wrapping the bounds check.
    setup_map(&m, 1, bt3, bi3, 1);
    fill_vram(0xEE);
    g_vram_free = GFX_VRAM_SIZE + 64;
    clut_before = m.texref[0].clut;
    cache_textures_in_vram(&m);
    CHECK(m.vram_textures == 0 && m.vram_bytes == 0, "offset past VRAM places nothing");
    CHECK(m.texref[0].clut == clut_before, "offset past VRAM keeps RAM pointers");
    free(m.texref);

    if (g_fail) return 1;
    printf("PASS  VRAM texture packing (16-byte level padding, alignment, bounds, skip)\n");
    return 0;
}
