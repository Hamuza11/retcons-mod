#pragma once
#include <psptypes.h>

void sceGumMatrixMode(int mode);
void sceGumLoadMatrix(const ScePspFMatrix4 *m);
void sceGumLoadIdentity(void);
void sceGumUpdateMatrix(void);
