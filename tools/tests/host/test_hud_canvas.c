// Host test for the growing HUD canvas in psp/src/hud.c.
// Includes hud.c with debug-screen and GU stubs; checks heap growth, copied lines and texture size.
#include <malloc.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <psptypes.h>
#include <pspdebug.h>
#include <pspdisplay.h>
#include <pspgu.h>
#include <pspkernel.h>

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
#include "hud.c"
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

// --- Debug screen stub: writes a marker for the first glyph in the line ---------------------------
static u32 *g_dbg_base;
static int g_dbg_x, g_dbg_y;

void pspDebugScreenInitEx(void *vram, int mode, int setup) {
    (void)vram;
    (void)mode;
    (void)setup;
}
void pspDebugScreenEnableBackColor(int enable) { (void)enable; }
void pspDebugScreenSetTextColor(unsigned int color) { (void)color; }
void pspDebugScreenSetBase(u32 *base) {
    g_dbg_base = base;
}
void pspDebugScreenSetXY(int x, int y) {
    g_dbg_x = x;
    g_dbg_y = y;
}
int pspDebugScreenPrintData(const char *buf, int len) {
    if (!g_dbg_base || len <= 0) return 0;
    unsigned char ch = (unsigned char)buf[0];
    for (int row = 0; row < 8; row++) {
        u32 *line = g_dbg_base + (size_t)(g_dbg_y * 8 + row) * CANVAS_W + g_dbg_x * 8;
        line[0] = 0x5A000000u | (u32)ch;
        line[1] = 0x5B000000u | ((u32)ch << 8) | (u32)row;
    }
    return len;
}

// --- GU stubs -------------------------------------------------------------------------------------
static unsigned char g_gu_mem[65536] __attribute__((aligned(16)));
static const void *g_tex_ptr;
static int g_tex_w, g_tex_h, g_tex_stride;
static int g_tex_calls, g_draw_calls;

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
void sceGuClutLoad(int blocks, const void *data) { (void)blocks; (void)data; }
void sceGuTexMode(int psm, int max_levels, int mipmap, int swizzle) { (void)psm; (void)max_levels; (void)mipmap; (void)swizzle; }
void sceGuTexImage(int level, int width, int height, int stride, const void *data) {
    (void)level;
    g_tex_w = width;
    g_tex_h = height;
    g_tex_stride = stride;
    g_tex_ptr = data;
    g_tex_calls++;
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
void sceKernelDcacheWritebackRange(const void *p, unsigned int bytes) { (void)p; (void)bytes; }
void sceKernelDcacheWritebackAll(void) {}

static int next_pow2(int v) {
    int p = 1;
    while (p < v) p <<= 1;
    return p;
}

static void check_markers(int lines) {
    for (int line = 0; line < lines; line++) {
        u32 ch = (u32)('0' + line);
        for (int row = 0; row < 8; row++) {
            u32 *p = &g_canvas[(size_t)(line * 8 + row) * CANVAS_W];
            if (p[0] != (0x5A000000u | ch)) {
                fprintf(stderr, "  FAIL line %d: marker of line %d row %d lost\n", __LINE__, line, row);
                g_fail = 1;
                return;
            }
        }
        if (g_canvas[(size_t)(line * 8) * CANVAS_W + 1] != (0x5B000000u | (ch << 8))) {
            fprintf(stderr, "  FAIL line %d: second word of line %d lost\n", __LINE__, line);
            g_fail = 1;
            return;
        }
    }
}

int main(void) {
    hud_init();
    hud_begin();
    int lines = 0;
    int tex_calls_before = g_tex_calls;
    hud_draw(); // nothing to draw
    CHECK(g_tex_calls == tex_calls_before, "hud_draw with no lines does not bind a texture");

    for (int i = 0; i < MAX_LINES; i++) {
        unsigned int *before_ptr = g_canvas;
        int before_lines = g_canvas_lines;
        int before_allocs = g_nallocs;
        int before_frees = g_nfreed;

        hud_print(0, 0, 0xFFFFFFFFu, "%c", '0' + i);
        lines++;
        CHECK(g_num_lines == lines, "line count grows");

        int want_lines = next_pow2(lines);
        if (want_lines > MAX_LINES) want_lines = MAX_LINES;
        CHECK(g_canvas_lines == want_lines, "canvas line capacity grows to the next power of two");
        if (want_lines != before_lines) {
            CHECK(g_nallocs == before_allocs + 1, "growth allocates once");
            CHECK(g_alloc_sizes[g_nallocs - 1] == (size_t)CANVAS_W * want_lines * 8 * sizeof(unsigned int),
                  "growth allocates the right byte size");
            CHECK(g_canvas == g_allocs[g_nallocs - 1], "canvas points at the new block");
            if (before_ptr == g_canvas_small) {
                CHECK(g_nfreed == before_frees, "static first line is not freed");
            } else {
                CHECK(g_nfreed == before_frees + 1 && freed_contains(before_ptr), "old heap canvas is freed");
            }
        } else {
            CHECK(g_canvas == before_ptr && g_nallocs == before_allocs, "no growth inside a capacity step");
        }
        CHECK(!freed_contains(g_canvas_small), "static first line stays valid");
        check_markers(lines);

        int draws_before = g_draw_calls;
        hud_draw();
        CHECK(g_draw_calls == draws_before + 1, "lines drawn");
        int want_tex_h = next_pow2(lines * 8);
        CHECK(g_tex_ptr == g_canvas, "texture points at the canvas");
        CHECK(g_tex_w == CANVAS_W && g_tex_stride == CANVAS_W, "canvas texture stride");
        CHECK(g_tex_h == want_tex_h, "texture height is the next power of two");
    }

    CHECK(g_canvas_lines == MAX_LINES && g_nallocs == 5, "five heap growths up to 32 lines");
    CHECK(g_nfreed == 4, "four old heap canvases freed");
    CHECK(g_alloc_sizes[0] == 32768 && g_alloc_sizes[1] == 65536 && g_alloc_sizes[2] == 131072 &&
              g_alloc_sizes[3] == 262144 && g_alloc_sizes[4] == 524288,
          "growth sizes double up to 512 KB");

    // A 33rd line is ignored.
    unsigned int *full_ptr = g_canvas;
    int full_allocs = g_nallocs, full_frees = g_nfreed;
    hud_print(0, 0, 0xFFFFFFFFu, "Z");
    CHECK(g_num_lines == MAX_LINES, "33rd line dropped");
    CHECK(g_canvas == full_ptr && g_nallocs == full_allocs && g_nfreed == full_frees, "33rd line changes nothing");
    check_markers(MAX_LINES);
    hud_draw();
    CHECK(g_tex_h == 256, "maximum texture height");

    if (g_fail) return 1;
    printf("PASS  HUD canvas growth (1 -> 32 lines, copy, free, texture height)\n");
    return 0;
}
