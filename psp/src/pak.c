#include "pak.h"
#include "mem.h"
#include "pakz.h"

#include <malloc.h>
#include <pspgu.h>
#include <pspiofilemgr.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef PS2
void gu_texture_cache_invalidate(void);
#endif

static char g_error[96];

const char *pak_last_error(void) {
    return g_error;
}

static int read_all(SceUID fd, unsigned char *p, unsigned int left) {
    while (left > 0) {
        int chunk = left > 1024 * 1024 ? 1024 * 1024 : (int)left;
        int got = sceIoRead(fd, p, chunk);
        if (got <= 0) return -1;
        p += got;
        left -= (unsigned int)got;
    }
    return 0;
}

static int file_read_cb(void *ctx, void *buf, unsigned int n) {
    return sceIoRead(*(SceUID *)ctx, buf, n);
}

// Reads with a byte budget, so a packed block inside a bigger file cannot run into the next one.
typedef struct {
    SceUID fd;
    unsigned int left;
} RangeReader;

static int range_read_cb(void *ctx, void *buf, unsigned int n) {
    RangeReader *r = ctx;
    if (n > r->left) n = r->left;
    if (!n) return 0;
    int got = sceIoRead(r->fd, buf, n);
    if (got > 0) r->left -= (unsigned int)got;
    return got;
}

static int read_at(SceUID fd, unsigned int offset, void *buf, unsigned int n) {
    if (sceIoLseek(fd, offset, PSP_SEEK_SET) != (SceOff)offset) return -1;
    return n ? read_all(fd, buf, n) : 0;
}

void *pak_read_file(const char *path, unsigned int *size_out) {
    g_error[0] = 0;
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) {
        snprintf(g_error, sizeof(g_error), "open failed (0x%08X)", (unsigned int)fd);
        return NULL;
    }
    SceOff size = sceIoLseek(fd, 0, PSP_SEEK_END);
    sceIoLseek(fd, 0, PSP_SEEK_SET);
    if (size <= 0 || size > 256 * 1024 * 1024) {
        snprintf(g_error, sizeof(g_error), "bad size (%lld)", (long long)size);
        sceIoClose(fd);
        return NULL;
    }
    // RPKZ/RPKX-packed? Then the header says how big the unpacked file is, and we unpack it
    // straight from the Memory Stick into one buffer: RAM stays at the unpacked size plus the
    // small input buffer and decoder tables.
    unsigned char hdr[PAKZ_MAX_HEADER_SIZE];
    int hdr_bytes = size < PAKZ_MAX_HEADER_SIZE ? (int)size : PAKZ_MAX_HEADER_SIZE;
    int have_hdr = hdr_bytes >= PAKZ_HEADER_SIZE && sceIoRead(fd, hdr, hdr_bytes) == hdr_bytes;
    unsigned int raw_size = 0;
    int packed = have_hdr ? pakz_parse_header(hdr, &raw_size) : 0;
    if (packed != 0) {
        if (packed < 0 || raw_size > 256u * 1024u * 1024u) {
            snprintf(g_error, sizeof(g_error), "bad compressed file");
            sceIoClose(fd);
            return NULL;
        }
        void *buf = memalign(64, raw_size);
        if (!buf) {
            snprintf(g_error, sizeof(g_error), "no room for %uK (%s heap %u/%uK)", raw_size / 1024, mem_tier_name(),
                     (unsigned int)(mem_heap_used() / 1024), (unsigned int)(mem_heap_total() / 1024));
            sceIoClose(fd);
            return NULL;
        }
        sceIoLseek(fd, 0, PSP_SEEK_SET); // pakz_unpack_stream reads the header itself
        if (pakz_unpack_stream(file_read_cb, &fd, buf, raw_size) != 0) {
            snprintf(g_error, sizeof(g_error), "bad compressed file");
            free(buf);
            sceIoClose(fd);
            return NULL;
        }
        sceIoClose(fd);
        *size_out = raw_size;
#ifdef PS2
        gu_texture_cache_invalidate();
#endif
        return buf;
    }
    sceIoLseek(fd, 0, PSP_SEEK_SET);
    void *buf = memalign(64, (size_t)size);
    if (!buf) {
        // How short we are: the biggest block left, and the heap used / its size
        snprintf(g_error, sizeof(g_error), "no room for %uK (%s heap %u/%uK)", (unsigned int)(size / 1024),
                 mem_tier_name(), (unsigned int)(mem_heap_used() / 1024), (unsigned int)(mem_heap_total() / 1024));
        sceIoClose(fd);
        return NULL;
    }
    if (read_all(fd, buf, (unsigned int)size) != 0) {
        snprintf(g_error, sizeof(g_error), "read failed");
        free(buf);
        sceIoClose(fd);
        return NULL;
    }
    sceIoClose(fd);
    *size_out = (unsigned int)size;
#ifdef PS2
    // A new file may reuse the address of a freed one, so GS-side texture copies keyed by
    // address are no longer trustworthy.
    gu_texture_cache_invalidate();
#endif
    return buf;
}

int pak_read_range(const char *path, unsigned int offset, void *dst, unsigned int size) {
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) return -1;
    int ok = sceIoLseek(fd, offset, PSP_SEEK_SET) == (SceOff)offset;
    unsigned char *p = dst;
    unsigned int left = size;
    while (ok && left > 0) {
        int chunk = left > 1024 * 1024 ? 1024 * 1024 : (int)left;
        int got = sceIoRead(fd, p, chunk);
        if (got <= 0) {
            ok = 0;
            break;
        }
        p += got;
        left -= (unsigned int)got;
    }
    sceIoClose(fd);
#ifdef PS2
    gu_texture_cache_invalidate(); // dst may hold a different texture than last time
#endif
    return ok ? 0 : -1;
}

void *pak_read_range_unpacked(const char *path, unsigned int offset, unsigned int size, unsigned int *raw_size) {
    // Stream a packed block straight from the Memory Stick into its result buffer: no compressed copy in RAM.
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) return NULL;
    unsigned char hdr[PAKZ_MAX_HEADER_SIZE];
    memset(hdr, 0, sizeof(hdr));
    unsigned int hlen = size < PAKZ_MAX_HEADER_SIZE ? size : PAKZ_MAX_HEADER_SIZE;
    unsigned int want = 0;
    int packed = 0;
    if (size >= PAKZ_HEADER_SIZE && read_at(fd, offset, hdr, hlen) == 0) {
        packed = pakz_parse_header(hdr, &want);
        if (packed < 0) {
            sceIoClose(fd);
            return NULL;
        }
    }
    if (packed > 0) {
        if (want == 0 || want > 256u * 1024u * 1024u) {
            sceIoClose(fd);
            return NULL;
        }
        void *raw = memalign(64, want);
        if (!raw) {
            sceIoClose(fd);
            return NULL;
        }
        if (sceIoLseek(fd, offset, PSP_SEEK_SET) != (SceOff)offset) {
            free(raw);
            sceIoClose(fd);
            return NULL;
        }
        RangeReader rr = {fd, size};
        int ok = pakz_unpack_stream(range_read_cb, &rr, raw, want) == 0;
        sceIoClose(fd);
        if (!ok) {
            free(raw);
            return NULL;
        }
        *raw_size = want;
        return raw;
    }
    // Raw block (unpacked data, or one that was not worth packing)
    void *raw = memalign(64, size ? size : 1);
    if (!raw) {
        sceIoClose(fd);
        return NULL;
    }
    if ((size && read_at(fd, offset, raw, size) != 0)) {
        free(raw);
        sceIoClose(fd);
        return NULL;
    }
    sceIoClose(fd);
    *raw_size = size;
    return raw;
}

int pak_read_range_to(const char *path, unsigned int offset, unsigned int size, void *dst, unsigned int dst_size) {
    // The same streaming path for small blobs that unpack straight into a caller's buffer (icons, thumbnails).
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) return -1;
    unsigned char hdr[PAKZ_MAX_HEADER_SIZE];
    memset(hdr, 0, sizeof(hdr));
    unsigned int hlen = size < PAKZ_MAX_HEADER_SIZE ? size : PAKZ_MAX_HEADER_SIZE;
    unsigned int want = 0;
    int kind = 0;
    if (size >= PAKZ_HEADER_SIZE && read_at(fd, offset, hdr, hlen) == 0) {
        kind = pakz_parse_header(hdr, &want);
        if (kind < 0) {
            sceIoClose(fd);
            return -1;
        }
    }
    if (kind > 0) {
        if (want != dst_size || sceIoLseek(fd, offset, PSP_SEEK_SET) != (SceOff)offset) {
            sceIoClose(fd);
            return -1;
        }
        RangeReader rr = {fd, size};
        int ok = pakz_unpack_stream(range_read_cb, &rr, dst, dst_size) == 0;
        sceIoClose(fd);
        return ok ? 0 : -1;
    }
    if (size != dst_size) {
        sceIoClose(fd);
        return -1;
    }
    int ok = size ? read_at(fd, offset, dst, size) : 0;
    sceIoClose(fd);
    return ok == 0 ? 0 : -1;
}

int pak_file_exists(const char *path) {
    SceIoStat st;
    return sceIoGetstat(path, &st) >= 0;
}

const PmapSection *pak_find(const void *file, uint32_t id) {
    const PmapHeader *h = file;
    const PmapSection *s = (const PmapSection *)(h + 1);
    for (uint32_t i = 0; i < h->num_sections; i++) {
        if (s[i].id == id) {
            return &s[i];
        }
    }
    return NULL;
}

void pak_bind_texture(const void *file, const PmapTexture *t) {
    const unsigned char *base = file;
    sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
    sceGuClutLoad(256 / 8, base + t->clut_ofs);
    sceGuTexMode(GU_PSM_T8, t->levels - 1, 0, GU_TRUE);
    for (int l = 0; l < t->levels; l++) {
        int w = t->width >> l, h = t->height >> l;
        sceGuTexImage(l, w, h, w, base + t->level_ofs[l]);
    }
}
