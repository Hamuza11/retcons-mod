#pragma once
#include <psptypes.h>

enum {
    GU_FALSE = 0,
    GU_TRUE = 1,
    GU_TEXTURE_2D = 1,
    GU_DEPTH_TEST,
    GU_FOG,
    GU_CULL_FACE,
    GU_LIGHTING,
    GU_ALPHA_TEST,
    GU_BLEND,
    GU_SCISSOR_TEST,
    GU_DITHER,
    GU_CLIP_PLANES,
    GU_FRAGMENT_2X,
    GU_PSM_5650,
    GU_PSM_4444,
    GU_PSM_8888,
    GU_PSM_T8,
    GU_TEXTURE_16BIT,
    GU_TEXTURE_32BITF,
    GU_COLOR_8888,
    GU_VERTEX_16BIT,
    GU_VERTEX_32BITF,
    GU_INDEX_16BIT,
    GU_TRANSFORM_2D,
    GU_TRANSFORM_3D,
    GU_ADD,
    GU_SRC_ALPHA,
    GU_ONE_MINUS_SRC_ALPHA,
    GU_TFX_MODULATE,
    GU_TCC_RGB,
    GU_TCC_RGBA,
    GU_CLAMP,
    GU_REPEAT,
    GU_SMOOTH,
    GU_LINEAR,
    GU_NEAREST,
    GU_NEAREST_MIPMAP_NEAREST,
    GU_LINEAR_MIPMAP_LINEAR,
    GU_TEXTURE_AUTO,
    GU_GREATER,
    GU_SPRITES,
    GU_TRIANGLES,
    GU_TRIANGLE_STRIP,
    GU_MODEL,
    GU_CCW,
    GU_CW,
};

void sceGuEnable(int flag);
void sceGuDisable(int flag);
void sceGuDepthMask(int mask);
void sceGuBlendFunc(int op, int src, int dst, int src_fix, int dst_fix);
void sceGuTexFunc(int tfx, int tcc);
void sceGuTexWrap(int u, int v);
void sceGuTexScale(float u, float v);
void sceGuTexOffset(float u, float v);
void sceGuShadeModel(int mode);
void sceGuClutMode(int psm, int shift, int mask, int offset);
void sceGuClutLoad(int blocks, const void *data);
void sceGuTexMode(int psm, int max_levels, int mipmap, int swizzle);
void sceGuTexImage(int level, int width, int height, int stride, const void *data);
void sceGuTexFilter(int min, int mag);
void *sceGuGetMemory(int size);
void sceGuDrawArray(int prim, int vtype, int count, const void *indices, const void *verts);
void sceGuAlphaFunc(int func, int value, int mask);
void sceGuFrontFace(int order);
void sceGuTexLevelMode(int mode, float bias);
void sceGuTexFlush(void);
void sceGuFinish(void);
void sceGuSync(int mode, int what);
