#pragma once
#include <psptypes.h>

#define PSP_THREAD_ATTR_USER 0
#define PSP_O_RDONLY 1
#define PSP_SEEK_SET 0
#define PSP_SEEK_END 2

void sceKernelDcacheWritebackAll(void);
void sceKernelDcacheWritebackRange(const void *p, unsigned int bytes);
