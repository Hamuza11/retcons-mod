#pragma once
#include <psptypes.h>

typedef struct {
    int st_mode;
} SceIoStat;

typedef struct {
    SceIoStat d_stat;
    char d_name[256];
} SceIoDirent;

SceUID sceIoDopen(const char *dir);
int sceIoDread(SceUID fd, SceIoDirent *dir);
int sceIoDclose(SceUID fd);
int sceIoMkdir(const char *dir, int mode);
int sceIoRemove(const char *path);
