#pragma once

// Shared helpers for the sectioned asset files (.pmap maps, .ppak prop packs).
// Files, and single blocks inside props_x*.ppak, may be RPKX/RPKZ-packed (pakz.h); the helpers here
// unpack them transparently, so callers always get the raw container they expect.

#include "pmap_format.h"

// Reads a whole file into a 64-byte-aligned buffer (free() it), unpacking it if it is RPKX/RPKZ.
// NULL on failure.
void *pak_read_file(const char *path, unsigned int *size_out);
// Why the last pak_read_file returned NULL ("" if it didn't)
const char *pak_last_error(void);
// Reads size bytes at offset of a file into dst. 0 on success. Does not unpack.
int pak_read_range(const char *path, unsigned int offset, void *dst, unsigned int size);
// Reads a range (an RPKX/RPKZ block or raw bytes) into a new 64-byte-aligned buffer (free() it) and
// reports its unpacked size. NULL on failure or a damaged block.
void *pak_read_range_unpacked(const char *path, unsigned int offset, unsigned int size, unsigned int *raw_size);
// Reads a range into dst, unpacking it when it is an RPKX/RPKZ block; dst_size must be the unpacked
// size. Raw data is copied as it is when size == dst_size. 0 on success.
int pak_read_range_to(const char *path, unsigned int offset, unsigned int size, void *dst, unsigned int dst_size);
int pak_file_exists(const char *path);
const PmapSection *pak_find(const void *file, uint32_t id);
// Binds a T8 texture with its CLUT and mip levels; file is the buffer the offsets are relative to.
void pak_bind_texture(const void *file, const PmapTexture *t);
