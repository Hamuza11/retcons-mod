// Host test for heap thumbnails and ui_thumbs_unload() in psp/src/ui.c.
// Includes ui.c with SDK/pak/GU stubs and checks allocation, drawing, unload and reload.
#include <malloc.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <psptypes.h>
#include <pspgu.h>
#include <pspkernel.h>

#include "pak.h"
#include "pmap_format.h"

static void *g_allocs[16];
static size_t g_alloc_sizes[16];
static int g_nallocs;
static void *g_freed[64];
static int g_nfreed;
static void libc_free_keep(void *p) {
    free(p);
}
static void *libc_memalign_keep(size_t align, size_t size) {
    return memalign(align, size);
}
static void q_free_impl(void *p) {
    if (p && g_nfreed < 64) g_freed[g_nfreed++] = p;
    libc_free_keep(p);
}
static void *q_memalign_impl(size_t align, size_t size) {
    void *p = libc_memalign_keep(align, size);
    if (p && g_nallocs < 16) {
        g_allocs[g_nallocs] = p;
        g_alloc_sizes[g_nallocs] = size;
        g_nallocs++;
    }
    return p;
}

#define free q_free_impl
#define memalign q_memalign_impl
#include "ui.c"
#undef free
#undef memalign

static int g_fail;
#define CHECK(cond, msg)                                                               \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL line %d: %s\n", __LINE__, msg);                   \
            g_fail = 1;                                                                \
        }                                                                              \
    } while (0)

static int freed_contains(const void *p) {
    for (int i = 0; i < g_nfreed; i++) {
        if (g_freed[i] == p) return 1;
    }
    return 0;
}

// --- Synthetic ui.pak and thumbs.pak --------------------------------------------------------------
#define UI_PAK_BYTES 256
static unsigned char g_ui_pak[UI_PAK_BYTES];
#define THUMB_FILE_BYTES (16 + 2 * 40 + 2 * THUMB_BYTES)
static unsigned char g_thumb_pak[THUMB_FILE_BYTES];
static int g_read_count;
static const void *g_last_read_dst;

static void put32(unsigned char *p, uint32_t v) {
    p[0] = (unsigned char)v;
    p[1] = (unsigned char)(v >> 8);
    p[2] = (unsigned char)(v >> 16);
    p[3] = (unsigned char)(v >> 24);
}

static unsigned char thumb_byte(int thumb, size_t k) {
    if (k < 1024) return (unsigned char)(0x10 + thumb * 0x20 + (k & 0x3F));
    return (unsigned char)(0x80 + thumb * 0x10 + (k & 0x0F));
}

static void build_files(void) {
    memset(g_ui_pak, 0, sizeof(g_ui_pak));
    memcpy(g_ui_pak, "PUI ", 4);
    PmapHeader *h = (PmapHeader *)g_ui_pak;
    h->version = 1;
    h->num_sections = 2;
    PmapSection *s = (PmapSection *)(h + 1);
    s[0].id = PMAP_SECTION_ID('F', 'N', 'T', 'S');
    s[0].offset = 128;
    s[1].id = PMAP_SECTION_ID('I', 'M', 'G', 'S');
    s[1].offset = 128;

    memset(g_thumb_pak, 0, sizeof(g_thumb_pak));
    memcpy(g_thumb_pak, "PTH2", 4);
    put32(g_thumb_pak + 4, 2);
    uint32_t data_ofs = 16 + 2 * 40;
    ThumbRec *rec = (ThumbRec *)(g_thumb_pak + 16);
    memcpy(rec[0].map, "mapA", 5);
    rec[0].offset = data_ofs;
    rec[0].size = THUMB_BYTES;
    memcpy(rec[1].map, "mapB", 5);
    rec[1].offset = data_ofs + THUMB_BYTES;
    rec[1].size = THUMB_BYTES;
    for (int t = 0; t < 2; t++) {
        unsigned char *blob = g_thumb_pak + data_ofs + t * THUMB_BYTES;
        for (size_t k = 0; k < THUMB_BYTES; k++) blob[k] = thumb_byte(t, k);
    }
}

void *pak_read_file(const char *path, unsigned int *size_out) {
    if (strcmp(path, "data/ui.pak") != 0) return NULL;
    *size_out = sizeof(g_ui_pak);
    return g_ui_pak;
}

const PmapSection *pak_find(const void *file, uint32_t id) {
    const PmapHeader *h = (const PmapHeader *)file;
    const PmapSection *s = (const PmapSection *)(h + 1);
    for (uint32_t i = 0; i < h->num_sections; i++) {
        if (s[i].id == id) return &s[i];
    }
    return NULL;
}

int pak_read_range(const char *path, unsigned int offset, void *dst, unsigned int size) {
    if (strcmp(path, "data/thumbs.pak") != 0 || offset > sizeof(g_thumb_pak) ||
        size > sizeof(g_thumb_pak) - offset)
        return -1;
    memcpy(dst, g_thumb_pak + offset, size);
    return 0;
}

int pak_read_range_to(const char *path, unsigned int offset, unsigned int size, void *dst, unsigned int dst_size) {
    if (strcmp(path, "data/thumbs.pak") != 0 || size != dst_size || offset > sizeof(g_thumb_pak) ||
        size > sizeof(g_thumb_pak) - offset)
        return -1;
    g_read_count++;
    g_last_read_dst = dst;
    memcpy(dst, g_thumb_pak + offset, size);
    return 0;
}

// --- GU stubs -------------------------------------------------------------------------------------
static unsigned char g_gu_mem[65536] __attribute__((aligned(16)));
static const void *g_tex_ptr, *g_clut_ptr;
static int g_tex_w, g_tex_h, g_draw_calls;

void sceGuEnable(int flag) { (void)flag; }
void sceGuDisable(int flag) { (void)flag; }
void sceGuDepthMask(int mask) { (void)mask; }
void sceGuBlendFunc(int op, int src, int dst, int sf, int df) { (void)op; (void)src; (void)dst; (void)sf; (void)df; }
void sceGuTexFunc(int tfx, int tcc) { (void)tfx; (void)tcc; }
void sceGuTexWrap(int u, int v) { (void)u; (void)v; }
void sceGuTexScale(float u, float v) { (void)u; (void)v; }
void sceGuTexOffset(float u, float v) { (void)u; (void)v; }
void sceGuShadeModel(int mode) { (void)mode; }
void sceGuClutMode(int psm, int shift, int mask, int offset) { (void)psm; (void)shift; (void)mask; (void)offset; }
void sceGuClutLoad(int blocks, const void *data) { (void)blocks; g_clut_ptr = data; }
void sceGuTexMode(int psm, int max_levels, int mipmap, int swizzle) { (void)psm; (void)max_levels; (void)mipmap; (void)swizzle; }
void sceGuTexImage(int level, int width, int height, int stride, const void *data) {
    (void)level;
    g_tex_w = width;
    g_tex_h = height;
    g_tex_ptr = data;
    (void)stride;
}
void sceGuTexFilter(int min, int mag) { (void)min; (void)mag; }
void *sceGuGetMemory(int size) {
    if (size > (int)sizeof(g_gu_mem)) return NULL;
    return g_gu_mem;
}
void sceGuDrawArray(int prim, int vtype, int count, const void *indices, const void *verts) {
    (void)prim;
    (void)vtype;
    (void)count;
    (void)indices;
    (void)verts;
    g_draw_calls++;
}
void sceGuAlphaFunc(int func, int value, int mask) { (void)func; (void)value; (void)mask; }
void sceGuFrontFace(int order) { (void)order; }
void sceGuTexLevelMode(int mode, float bias) { (void)mode; (void)bias; }
void sceGuTexFlush(void) {}
void sceGuFinish(void) {}
void sceGuSync(int mode, int what) { (void)mode; (void)what; }
void sceKernelDcacheWritebackAll(void) {}

static void check_thumb_in_gu(int thumb, const unsigned char *base) {
    CHECK(g_clut_ptr == base, "CLUT drawn from the thumbnail slot");
    CHECK(g_tex_ptr == base + 1024, "T8 image drawn after the CLUT");
    CHECK(g_tex_w == 128 && g_tex_h == 128, "thumbnail texture size");
    const unsigned char *clut = g_clut_ptr, *pix = g_tex_ptr;
    int ok = 1;
    for (size_t k = 0; k < 1024; k++) {
        if (clut[k] != thumb_byte(thumb, k)) ok = 0;
    }
    for (size_t k = 1024; k < 1024 + 256; k++) {
        if (pix[k - 1024] != thumb_byte(thumb, k)) ok = 0;
    }
    CHECK(ok, "thumbnail bytes copied into the slot");
}

int main(void) {
    build_files();
    CHECK(ui_load() == 0 && ui_ready(), "ui_load reads the synthetic pack");
    CHECK(g_num_thumbs == 2, "PTH2 thumbnail index loaded");
    CHECK(g_thumb_data == NULL && g_nallocs == 0, "thumbnails are not allocated at load");
    CHECK(ui_map_thumb("missing", 0, 0, 128, 128) == 0, "missing thumbnail is not drawn");
    CHECK(g_thumb_data == NULL && g_nallocs == 0, "missing thumbnail allocates nothing");

    ui_begin();
    CHECK(ui_map_thumb("mapA", 0, 0, 128, 128) == 1, "draw mapA thumbnail");
    CHECK(g_nallocs == 1 && g_alloc_sizes[0] == (size_t)THUMB_SLOTS * THUMB_BYTES, "thumbnail buffer allocated");
    unsigned char *alloc0 = g_allocs[0];
    CHECK(g_thumb_data == alloc0, "thumbnail slots live in the heap buffer");
    CHECK(g_read_count == 1 && g_last_read_dst == alloc0, "mapA read into a slot");
    CHECK(g_draw_calls == 1, "mapA drawn");
    check_thumb_in_gu(0, alloc0);

    // Same thumbnail in the same frame is reused without a read or allocation.
    CHECK(ui_map_thumb("mapA", 0, 0, 128, 128) == 1, "reuse mapA thumbnail");
    CHECK(g_read_count == 1 && g_nallocs == 1, "reuse reads nothing");

    // Unload frees the slots and clears them.
    ui_thumbs_unload();
    CHECK(g_thumb_data == NULL, "ui_thumbs_unload frees the buffer");
    CHECK(freed_contains(alloc0), "allocated thumbnail buffer was freed");
    for (int s = 0; s < THUMB_SLOTS; s++) CHECK(g_thumb_slot[s].thumb == -1, "thumbnail slot cleared");
    CHECK(ui_map_thumb("missing", 0, 0, 128, 128) == 0, "missing after unload draws nothing");
    CHECK(g_thumb_data == NULL && g_nallocs == 1, "missing after unload allocates nothing");

    // Reload mapB: allocates again and reads from the card again.
    CHECK(ui_map_thumb("mapB", 0, 0, 128, 128) == 1, "reload mapB after unload");
    CHECK(g_nallocs == 2 && g_alloc_sizes[1] == (size_t)THUMB_SLOTS * THUMB_BYTES, "buffer allocated again");
    unsigned char *alloc1 = g_allocs[1];
    CHECK(g_thumb_data == alloc1 && g_read_count == 2 && g_last_read_dst == alloc1, "mapB read after unload");
    check_thumb_in_gu(1, alloc1);

    // A free slot loads another thumbnail into the same buffer (two per frame are allowed).
    ui_begin();
    CHECK(ui_map_thumb("mapB", 0, 0, 128, 128) == 1, "draw loaded mapB");
    CHECK(ui_map_thumb("mapA", 0, 0, 128, 128) == 1, "load mapA in the second slot");
    CHECK(g_nallocs == 2 && g_read_count == 3, "second map uses the same buffer");
    CHECK(g_last_read_dst == alloc1 + THUMB_BYTES, "mapA loaded into slot 1");
    check_thumb_in_gu(0, (const unsigned char *)g_last_read_dst);

    // Double unload is safe.
    int frees_before = g_nfreed;
    ui_thumbs_unload();
    CHECK(freed_contains(alloc1) && g_thumb_data == NULL, "unload frees the second buffer");
    CHECK(g_nfreed == frees_before + 1, "unload frees once");
    ui_thumbs_unload();
    CHECK(g_nfreed == frees_before + 1, "second unload frees nothing");

    // Reload after the second unload.
    ui_begin();
    CHECK(ui_map_thumb("mapA", 0, 0, 128, 128) == 1, "reload mapA after second unload");
    CHECK(g_nallocs == 3 && g_read_count == 4, "mapA read plus new buffer");
    check_thumb_in_gu(0, g_allocs[2]);

    if (g_fail) return 1;
    printf("PASS  thumbnail unload and reload (heap slots, index kept, refetch)\n");
    return 0;
}
