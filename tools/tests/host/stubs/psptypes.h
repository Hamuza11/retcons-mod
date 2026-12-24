#pragma once
// Small host-side stand-ins for the PSP SDK headers, used by the RAM host tests.
#include <stddef.h>
#include <stdint.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;

typedef struct {
    float x, y, z;
} ScePspFVector3;

typedef struct {
    float x, y, z, w;
} ScePspFVector4;

typedef struct {
    ScePspFVector4 x, y, z, w;
} ScePspFMatrix4;

typedef struct {
    int x, y, z, w;
} ScePspIVector4;

typedef struct {
    ScePspIVector4 x, y, z, w;
} ScePspIMatrix4;

typedef int SceUID;
typedef unsigned int SceSize;
typedef long long SceOff;
typedef long long SceInt64;
typedef unsigned long long SceUInt64;
