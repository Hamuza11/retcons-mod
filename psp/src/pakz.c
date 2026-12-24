#include "pakz.h"

#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#include "lzma/LzmaDec.h"

// Bigger input chunks mean fewer Memory Stick reads and decoder calls while packed files load.
#define PAKZ_IO_BUF 16384

static uint32_t get32(const unsigned char *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int pakz_parse_header(const unsigned char *hdr, unsigned int *raw_size) {
    if (memcmp(hdr, PAKZ_MAGIC, 4) == 0) {
        uint32_t size = get32(hdr + 4);
        uint32_t flags = get32(hdr + 12);
        if (flags != 0 || size == 0) return -1;
        if (raw_size) *raw_size = size;
        return 1;
    }
    if (memcmp(hdr, PAKX_MAGIC, 4) == 0) {
        uint32_t size = get32(hdr + 4);
        uint32_t flags = get32(hdr + 12);
        if (flags != 0 || size == 0) return -1;
        if (hdr[16] >= 9 * 5 * 5) return -1; // invalid lc/lp/pb byte
        if (hdr[21] || hdr[22] || hdr[23]) return -1;
        if (raw_size) *raw_size = size;
        return 2;
    }
    return 0;
}

typedef struct {
    const unsigned char *p;
    unsigned int left;
} MemReader;

static int mem_read(void *ctx, void *buf, unsigned int n) {
    MemReader *m = ctx;
    if (n > m->left) n = m->left;
    if (n) memcpy(buf, m->p, n);
    m->p += n;
    m->left -= n;
    return (int)n;
}

// Regular files can return a short read; keep asking until n bytes are in or the file ends.
static int read_some(PakzReadFn read, void *ctx, unsigned char *buf, unsigned int n) {
    unsigned int got = 0;
    while (got < n) {
        int r = read(ctx, buf + got, n - got);
        if (r < 0) return -1;
        if (r == 0) break;
        got += (unsigned int)r;
    }
    return (int)got;
}

// --- zlib (RPKZ) ----------------------------------------------------------------------------------

static int unpack_zlib_read(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size, uint32_t want_crc) {
    z_stream z;
    memset(&z, 0, sizeof(z));
    if (inflateInit(&z) != Z_OK) return -1;
    unsigned char in[PAKZ_IO_BUF];
    unsigned char *out = dst;
    unsigned int total = 0;
    uint32_t crc = (uint32_t)crc32(0L, Z_NULL, 0);
    int done = 0, eof = 0, bad = 0;
    while (!done && !bad) {
        if (z.avail_in == 0 && !eof) {
            int n = read_some(read, ctx, in, sizeof(in));
            if (n < 0) {
                bad = 1;
                break;
            }
            if (n == 0) {
                eof = 1;
            } else {
                z.next_in = in;
                z.avail_in = (uInt)n;
            }
        }
        if (total >= dst_size) { // more output than the header promised, or the stream never ended
            bad = 1;
            break;
        }
        unsigned int room = dst_size - total;
        if (room > 65536) room = 65536;
        z.next_out = out + total;
        z.avail_out = room;
        int r = inflate(&z, eof && z.avail_in == 0 ? Z_FINISH : Z_NO_FLUSH);
        unsigned int made = room - z.avail_out;
        if (made) {
            crc = (uint32_t)crc32(crc, out + total, made);
            total += made;
        }
        if (r == Z_STREAM_END) {
            done = 1;
        } else if (r != Z_OK && r != Z_BUF_ERROR) {
            bad = 1;
        } else if (eof && z.avail_in == 0 && made == 0) {
            bad = 1; // the input ended before the stream did
        }
    }
    inflateEnd(&z);
    return (done && !bad && total == dst_size && crc == want_crc) ? 0 : -1;
}

// --- LZMA (RPKX) ----------------------------------------------------------------------------------

static void *lzma_alloc(const ISzAlloc *p, size_t n) {
    (void)p;
    return malloc(n);
}

static void lzma_free(const ISzAlloc *p, void *a) {
    (void)p;
    free(a);
}

static const ISzAlloc g_lzma_alloc = { lzma_alloc, lzma_free };

static int unpack_lzma_read(PakzReadFn read, void *ctx, const unsigned char *props, void *dst,
                            unsigned int dst_size, uint32_t want_crc) {
    CLzmaDec st;
    LzmaDec_Construct(&st);
    if (LzmaDec_AllocateProbs(&st, props, LZMA_PROPS_SIZE, &g_lzma_alloc) != SZ_OK) return -1;
    // The output buffer is the dictionary: the stream only refers back to bytes already decoded.
    st.dic = dst;
    st.dicBufSize = dst_size;
    LzmaDec_Init(&st);

    unsigned char in[PAKZ_IO_BUF];
    unsigned int in_left = 0, in_pos = 0;
    int eof = 0, done = 0, bad = 0;
    ELzmaStatus status = LZMA_STATUS_NOT_SPECIFIED;
    uint32_t crc = (uint32_t)crc32(0L, Z_NULL, 0);
    while (!done && !bad) {
        if (in_left == 0 && !eof) {
            int n = read_some(read, ctx, in, sizeof(in));
            if (n < 0) {
                bad = 1;
                break;
            }
            if (n == 0) eof = 1;
            in_pos = 0;
            in_left = (unsigned int)n;
        }
        SizeT in_len = in_left, before = st.dicPos;
        SRes res = LzmaDec_DecodeToDic(&st, dst_size, in + in_pos, &in_len, LZMA_FINISH_END, &status);
        // CRC the bytes as they are decoded: one pass over the output instead of a second full pass.
        if (st.dicPos > before && st.dicPos <= dst_size)
            crc = (uint32_t)crc32(crc, (const Bytef *)dst + before, (uInt)(st.dicPos - before));
        in_pos += (unsigned int)in_len;
        in_left -= (unsigned int)in_len;
        if (res != SZ_OK) {
            bad = 1;
        } else if (status == LZMA_STATUS_FINISHED_WITH_MARK) {
            done = 1; // caller checks the size and CRC
        } else if (status == LZMA_STATUS_NEEDS_MORE_INPUT) {
            if (eof && in_left == 0) bad = 1;
        } else if (st.dicPos >= dst_size) {
            bad = 1; // filled the buffer without an end marker (or the stream has too much data)
        } else if (eof && in_left == 0) {
            bad = 1; // input ended before the stream did
        }
    }
    LzmaDec_FreeProbs(&st, &g_lzma_alloc);
    if (!done || bad || st.dicPos != dst_size) return -1;
    return crc == want_crc ? 0 : -1;
}

// --- Unified API ----------------------------------------------------------------------------------

int pakz_unpack(const void *src, unsigned int src_size, void *dst, unsigned int dst_size) {
    if (src_size < PAKZ_HEADER_SIZE) return -1;
    const unsigned char *s = src;
    unsigned int raw_size = 0;
    int kind = pakz_parse_header(s, &raw_size);
    if (kind <= 0 || raw_size != dst_size) return -1;
    uint32_t want_crc = get32(s + 8);
    if (kind == 1) {
        MemReader m = {s + PAKZ_HEADER_SIZE, src_size - PAKZ_HEADER_SIZE};
        return unpack_zlib_read(mem_read, &m, dst, dst_size, want_crc);
    }
    if (src_size < PAKZ_HEADER_SIZE + LZMA_PROPS_SIZE) return -1;
    if (src_size < PAKX_HEADER_SIZE) return -1;
    SizeT dest_len = dst_size, in_len = src_size - PAKX_HEADER_SIZE;
    ELzmaStatus status = LZMA_STATUS_NOT_SPECIFIED;
    SRes res = LzmaDecode(dst, &dest_len, s + PAKX_HEADER_SIZE, &in_len, s + 16, LZMA_PROPS_SIZE,
                          LZMA_FINISH_END, &status, &g_lzma_alloc);
    if (res != SZ_OK || status != LZMA_STATUS_FINISHED_WITH_MARK || dest_len != dst_size) return -1;
    uint32_t crc = (uint32_t)crc32(0L, (const Bytef *)dst, dst_size);
    return crc == want_crc ? 0 : -1;
}

int pakz_unpack_stream(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size) {
    unsigned char hdr[PAKX_HEADER_SIZE];
    if (read_some(read, ctx, hdr, 4) != 4) return -1;
    int kind;
    unsigned int need;
    if (memcmp(hdr, PAKZ_MAGIC, 4) == 0) {
        kind = 1;
        need = PAKZ_HEADER_SIZE;
    } else if (memcmp(hdr, PAKX_MAGIC, 4) == 0) {
        kind = 2;
        need = PAKX_HEADER_SIZE;
    } else {
        return -1;
    }
    if (read_some(read, ctx, hdr + 4, need - 4) != (int)(need - 4)) return -1;
    unsigned int raw_size = 0;
    if (pakz_parse_header(hdr, &raw_size) != kind || raw_size != dst_size) return -1;
    uint32_t want_crc = get32(hdr + 8);
    if (kind == 1) return unpack_zlib_read(read, ctx, dst, dst_size, want_crc);
    return unpack_lzma_read(read, ctx, hdr + 16, dst, dst_size, want_crc);
}
