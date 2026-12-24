#pragma once
#include <psptypes.h>

void pspDebugScreenInitEx(void *vram, int mode, int setup);
void pspDebugScreenEnableBackColor(int enable);
void pspDebugScreenSetTextColor(unsigned int color);
void pspDebugScreenSetBase(u32 *base);
void pspDebugScreenSetXY(int x, int y);
int pspDebugScreenPrintData(const char *buf, int len);
