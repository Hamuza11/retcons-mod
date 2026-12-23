#include "pakz.h"

#include <string.h>
#include <zlib.h>

static uint32_t get32(const unsigned char *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int pakz_parse_header(const unsigned char *hdr, unsigned int *raw_size) {
    if (memcmp(hdr, PAKZ_MAGIC, 4) != 0) return 0;
    uint32_t size = get32(hdr + 4);
    uint32_t flags = get32(hdr + 12);
    if (flags != 0 || size == 0) return -1;
    if (raw_size) *raw_size = size;
    return 1;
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

static int unpack_read(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size, uint32_t want_crc) {
    z_stream z;
    memset(&z, 0, sizeof(z));
    if (inflateInit(&z) != Z_OK) return -1;
    unsigned char in[4096];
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

int pakz_unpack(const void *src, unsigned int src_size, void *dst, unsigned int dst_size) {
    if (src_size < PAKZ_HEADER_SIZE) return -1;
    unsigned int raw_size = 0;
    if (pakz_parse_header(src, &raw_size) != 1 || raw_size != dst_size) return -1;
    MemReader m = {(const unsigned char *)src + PAKZ_HEADER_SIZE, src_size - PAKZ_HEADER_SIZE};
    return unpack_read(mem_read, &m, dst, dst_size, get32((const unsigned char *)src + 8));
}

int pakz_unpack_stream(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size) {
    unsigned char hdr[PAKZ_HEADER_SIZE];
    if (read_some(read, ctx, hdr, sizeof(hdr)) != (int)sizeof(hdr)) return -1;
    unsigned int raw_size = 0;
    if (pakz_parse_header(hdr, &raw_size) != 1 || raw_size != dst_size) return -1;
    return unpack_read(read, ctx, dst, dst_size, get32(hdr + 8));
}
