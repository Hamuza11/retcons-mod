#pragma once

#include <stdint.h>

// Packed data containers for the game's files. Written by tools/bspconv/pakpack.py.
//
// RPKZ (zlib, 16-byte header, 1.17.0 and later):
//   char magic[4] "RPKZ"; uint32 raw_size; uint32 raw_crc32; uint32 flags (0); zlib stream
//
// RPKX (LZMA, 24-byte header, 1.18.0 and later; much smaller):
//   char magic[4] "RPKX"; uint32 raw_size; uint32 raw_crc32; uint32 flags (0);
//   uint8 lzma_props[5]; uint8 reserved[3] (0); raw LZMA1 stream (ends with a marker)
//
// The unpacked bytes are exactly the file the engine read before packing. RPKX decodes straight
// into the destination buffer, which is also used as the LZMA dictionary: peak RAM is the
// unpacked size plus a 16 KB input buffer and about 20 KB of probability tables. The CRC-32 is
// checked while decoding, so the output is only written once.

#define PAKZ_MAGIC "RPKZ"
#define PAKZ_HEADER_SIZE 16
#define PAKX_MAGIC "RPKX"
#define PAKX_HEADER_SIZE 24
#define PAKZ_MAX_HEADER_SIZE PAKX_HEADER_SIZE

// Reads up to n bytes into buf: returns the number read (0 at the end), or -1 on an I/O error.
typedef int (*PakzReadFn)(void *ctx, void *buf, unsigned int n);

// Returns 1 for an RPKZ header, 2 for an RPKX header, 0 when hdr is not packed, and -1 when it says
// RPKZ/RPKX but the header is damaged. Fills *raw_size. Pass at least PAKZ_HEADER_SIZE bytes; RPKX
// headers need PAKX_HEADER_SIZE.
int pakz_parse_header(const unsigned char *hdr, unsigned int *raw_size);
// Unpacks a complete container (header and stream) in memory into dst. dst_size must equal raw_size.
// Checks the CRC-32 of the unpacked bytes. Returns 0 on success.
int pakz_unpack(const void *src, unsigned int src_size, void *dst, unsigned int dst_size);
// The same, reading the container through a callback: keeps RAM at the unpacked size plus the small
// input buffer and decoder tables, which is what makes packed maps and big packs fit on a PSP-1000.
int pakz_unpack_stream(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size);
