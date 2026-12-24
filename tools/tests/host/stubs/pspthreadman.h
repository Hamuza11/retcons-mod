#pragma once
#include <psptypes.h>

typedef int (*SceKernelThreadEntry)(SceSize args, void *argp);

SceUID sceKernelCreateSema(const char *name, int attr, int init, int max, void *opt);
int sceKernelDeleteSema(SceUID sema);
int sceKernelWaitSema(SceUID sema, int signal, unsigned int *timeout);
int sceKernelSignalSema(SceUID sema, int signal);
SceUID sceKernelCreateThread(const char *name, SceKernelThreadEntry entry, int prio, int stack_size,
                             unsigned int attr, void *opt);
int sceKernelStartThread(SceUID thid, unsigned int arglen, void *argp);
int sceKernelWaitThreadEnd(SceUID thid, unsigned int *timeout);
int sceKernelDeleteThread(SceUID thid);
