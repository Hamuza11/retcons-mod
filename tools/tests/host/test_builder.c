// Host test for psp/src/builder.c: grid snapping and linked-prop collection.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <psptypes.h>
#include "builder.h"

static int g_fail;
#define CHECK(cond, msg)                                                               \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL line %d: %s\n", __LINE__, msg);                   \
            g_fail = 1;                                                                \
        }                                                                              \
    } while (0)

static int near(float a, float b) {
    float d = a - b;
    return d > -0.001f && d < 0.001f;
}

static Body body(int active, int lib, float life) {
    Body b;
    memset(&b, 0, sizeof(b));
    b.active = active;
    b.lib = lib;
    b.life = life;
    return b;
}

static Joint joint(int active, int a, int b) {
    Joint j;
    memset(&j, 0, sizeof(j));
    j.active = active;
    j.a = a;
    j.b = b;
    return j;
}

int main(void) {
    // Snapping: off, normal rounding, negative values and snapping to each grid.
    CHECK(near(builder_snap_value(13.0f, 0.0f), 13.0f), "off leaves the value alone");
    CHECK(near(builder_snap_value(13.0f, 8.0f), 16.0f), "rounds 13 up to 16");
    CHECK(near(builder_snap_value(11.0f, 8.0f), 8.0f), "rounds 11 down to 8");
    CHECK(near(builder_snap_value(-13.0f, 8.0f), -16.0f), "rounds negative values away from zero");
    CHECK(near(builder_snap_point(v3(5.0f, 13.0f, -3.0f), 8.0f).x, 8.0f), "snaps x");
    CHECK(near(builder_snap_point(v3(5.0f, 13.0f, -3.0f), 8.0f).y, 16.0f), "snaps y");
    CHECK(near(builder_snap_point(v3(5.0f, 13.0f, -3.0f), 8.0f).z, 0.0f), "snaps z to zero");
    vec3 off = builder_snap_point(v3(5.0f, 13.0f, -3.0f), 0.0f);
    CHECK(near(off.x, 5.0f) && near(off.y, 13.0f) && near(off.z, -3.0f), "off leaves a point alone");
    CHECK(builder_snap_sizes[0] == 0.0f && builder_snap_sizes[1] == 8.0f && builder_snap_sizes[2] == 16.0f &&
              builder_snap_sizes[3] == 32.0f && builder_snap_sizes[4] == 64.0f,
          "snap sizes match the options order");

    // Linked collection: 0 --weld-- 1 --rope-- 2, with 3 separate, 4 a map prop, 5 a world joint.
    Body bodies[MAX_BODIES];
    Joint joints[MAX_JOINTS];
    unsigned char out[MAX_BODIES];
    memset(bodies, 0, sizeof(bodies));
    memset(joints, 0, sizeof(joints));
    for (int i = 0; i < 7; i++) bodies[i] = body(1, 0, 0.0f);
    bodies[4] = body(1, 1, 0.0f); // map prop
    joints[0] = joint(1, 0, 1);
    joints[1] = joint(1, 1, 2);
    joints[2] = joint(1, 2, 4); // to a map prop: don't cross
    joints[3] = joint(1, 0, -1); // attached to the world
    joints[4] = joint(0, 1, 5); // inactive joint is ignored
    joints[5] = joint(1, 4, 5); // map prop to prop: don't cross
    int n = builder_collect_linked(0, bodies, joints, out);
    CHECK(n == 3, "collects the connected contraption");
    CHECK(out[0] && out[1] && out[2], "marks each linked prop");
    CHECK(!out[3] && !out[4] && !out[5] && !out[6], "leaves separate props, map props and far props out");

    // Starting in the middle collects the same component; disconnected start only itself.
    n = builder_collect_linked(2, bodies, joints, out);
    CHECK(n == 3 && out[0] && out[1] && out[2], "starting at the far end finds the whole group");
    n = builder_collect_linked(6, bodies, joints, out);
    CHECK(n == 1 && out[6], "an unlinked prop collects only itself");

    // Invalid starts and broken props.
    CHECK(builder_collect_linked(-1, bodies, joints, out) == 0, "negative start is rejected");
    CHECK(builder_collect_linked(MAX_BODIES, bodies, joints, out) == 0, "too-large start is rejected");
    CHECK(builder_collect_linked(4, bodies, joints, out) == 0, "map prop is rejected");
    bodies[6] = body(0, 0, 0.0f);
    CHECK(builder_collect_linked(6, bodies, joints, out) == 0, "inactive body is rejected");
    bodies[6] = body(1, 0, 1.0f);
    CHECK(builder_collect_linked(6, bodies, joints, out) == 0, "broken piece is rejected");
    bodies[2] = body(0, 0, 0.0f);
    n = builder_collect_linked(0, bodies, joints, out);
    CHECK(n == 2 && out[0] && out[1] && !out[2], "stops at an inactive link");

    if (g_fail) return 1;
    printf("PASS  builder snap and linked-prop collection\n");
    return 0;
}
