#pragma once

#include <stdint.h>

// RPKZ: transparent zlib-packed container for the game's data files. Written by
// tools/bspconv/pakpack.py; the whole-file layout is:
//   char magic[4] "RPKZ"; uint32 raw_size; uint32 raw_crc32; uint32 flags (0); zlib stream
// The unpacked bytes are exactly the file the engine used to read before packing.

#define PAKZ_MAGIC "RPKZ"
#define PAKZ_HEADER_SIZE 16

// Reads up to n bytes into buf: returns the number read (0 at the end), or -1 on an I/O error.
typedef int (*PakzReadFn)(void *ctx, void *buf, unsigned int n);

// Returns 1 when hdr is a valid 16-byte RPKZ header (16 bytes needed in hdr) and fills *raw_size;
// 0 when it is not an RPKZ header; -1 when it says RPKZ but is damaged.
int pakz_parse_header(const unsigned char *hdr, unsigned int *raw_size);
// Unpacks a complete container (header and stream) in memory into dst. dst_size must equal raw_size.
// Checks the CRC-32 of the unpacked bytes. Returns 0 on success.
int pakz_unpack(const void *src, unsigned int src_size, void *dst, unsigned int dst_size);
// The same, reading the container through a callback: keeps RAM at the unpacked size plus 4 KB,
// which is what makes packed maps and big packs fit on a PSP-1000.
int pakz_unpack_stream(PakzReadFn read, void *ctx, void *dst, unsigned int dst_size);
