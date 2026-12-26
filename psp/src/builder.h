#pragma once

#include "physics.h"

// Builder helpers for 2.0: grid snapping and blueprint capture. Kept apart from game.c so the
// placement rules can be tested on the host.

// Grid snap sizes in units: index 0 is off, then 8, 16, 32 and 64 (the same order as Options).
#define BUILDER_SNAP_COUNT 5
extern const float builder_snap_sizes[BUILDER_SNAP_COUNT];

// Rounds v to the nearest multiple of grid. grid <= 0 leaves v alone.
float builder_snap_value(float v, float grid);
vec3 builder_snap_point(vec3 p, float grid);

// Marks every prop connected to start through active joints (welds, ropes, hinges and the rest),
// including start. Map props, broken pieces and inactive bodies are not part of a blueprint.
// out must have room for MAX_BODIES bytes. Returns how many props were marked, or 0 if start
// is not a spawned prop.
int builder_collect_linked(int start, const Body *bodies, const Joint *joints, unsigned char *out);
