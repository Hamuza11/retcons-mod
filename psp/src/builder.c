#include "builder.h"

#include <math.h>
#include <string.h>

const float builder_snap_sizes[BUILDER_SNAP_COUNT] = {0.0f, 8.0f, 16.0f, 32.0f, 64.0f};

float builder_snap_value(float v, float grid) {
    if (!(grid > 0.0f)) return v;
    return floorf(v / grid + 0.5f) * grid;
}

vec3 builder_snap_point(vec3 p, float grid) {
    if (!(grid > 0.0f)) return p;
    return v3(builder_snap_value(p.x, grid), builder_snap_value(p.y, grid), builder_snap_value(p.z, grid));
}

int builder_collect_linked(int start, const Body *bodies, const Joint *joints, unsigned char *out) {
    memset(out, 0, MAX_BODIES);
    if (start < 0 || start >= MAX_BODIES) return 0;
    const Body *first = &bodies[start];
    if (!first->active || first->lib != 0 || first->life > 0.0f) return 0;
    int queue[MAX_BODIES], head = 0, tail = 0;
    out[start] = 1;
    queue[tail++] = start;
    while (head < tail) {
        int body = queue[head++];
        for (int j = 0; j < MAX_JOINTS; j++) {
            const Joint *jt = &joints[j];
            if (!jt->active) continue;
            int other;
            if (jt->a == body) {
                other = jt->b;
            } else if (jt->b == body) {
                other = jt->a;
            } else {
                continue;
            }
            if (other < 0 || other >= MAX_BODIES || out[other]) continue;
            const Body *b = &bodies[other];
            if (!b->active || b->lib != 0 || b->life > 0.0f) continue;
            out[other] = 1;
            queue[tail++] = other;
        }
    }
    return tail;
}
