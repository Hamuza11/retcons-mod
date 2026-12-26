// Host test for psp/src/builds.c: Build files written and read at an exact path (network blueprint temp files).
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "builds.h"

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
    return d > -0.002f && d < 0.002f;
}

int main(void) {
    const char *path = "/tmp/retcons_build_path_test.tmp";
    remove(path);
    Build a;
    memset(&a, 0, sizeof(a));
    snprintf(a.map, sizeof(a.map), "testroom");
    a.origin = v3(16.0f, -32.0f, 8.0f);
    a.yaw = 45.0f;
    a.num_props = 2;
    snprintf(a.props[0].name, sizeof(a.props[0].name), "Crate");
    snprintf(a.props[0].cat, sizeof(a.props[0].cat), "Construction");
    a.props[0].pos = v3(0.0f, 0.0f, 16.0f);
    a.props[0].rot = (quat){0.0f, 0.0f, 0.0f, 1.0f};
    a.props[0].tint = 0xFF112233u;
    a.props[0].mass = 10.0f;
    a.props[0].flags = BUILD_FROZEN;
    a.props[0].balloons = 1;
    snprintf(a.props[1].name, sizeof(a.props[1].name), "Barrel");
    snprintf(a.props[1].cat, sizeof(a.props[1].cat), "Construction");
    a.props[1].pos = v3(32.0f, 0.0f, 16.0f);
    a.props[1].rot = (quat){0.0f, 0.0f, 0.0f, 1.0f};
    a.props[1].tint = 0xFFFFFFFFu;
    a.props[1].mass = 14.0f;
    a.num_joints = 1;
    a.joints[0].active = 1;
    a.joints[0].type = JOINT_WELD;
    a.joints[0].a = 0;
    a.joints[0].b = 1;
    a.joints[0].la = v3(1.0f, 2.0f, 3.0f);
    a.joints[0].lb = v3(-1.0f, -2.0f, -3.0f);
    a.joints[0].rel = (quat){0.0f, 0.0f, 0.0f, 1.0f};
    a.num_forces = 1;
    a.forces[0].active = 1;
    a.forces[0].type = FORCE_THRUSTER;
    a.forces[0].body = 0;
    a.forces[0].on = 1;
    a.forces[0].ldir = v3(0.0f, 0.0f, 1.0f);
    a.forces[0].strength = 40000.0f;
    a.num_devices = 1;
    a.devices[0].type = 1;
    a.devices[0].body = 1;
    a.devices[0].on = 1;
    a.devices[0].colour = 3;
    a.devices[0].effect = 2;
    a.devices[0].target = 0;

    CHECK(build_write_path(path, &a) == 0, "writing a Build to a temp path succeeds");
    Build b;
    memset(&b, 0, sizeof(b));
    CHECK(build_read_path(path, &b) == 0, "reading it back succeeds");
    CHECK(strcmp(b.map, "testroom") == 0, "map survives");
    CHECK(near(b.origin.x, 16.0f) && near(b.origin.y, -32.0f) && near(b.origin.z, 8.0f) && near(b.yaw, 45.0f),
          "origin and yaw survive");
    CHECK(b.num_props == 2 && b.num_joints == 1 && b.num_forces == 1 && b.num_devices == 1, "counts survive");
    CHECK(strcmp(b.props[1].name, "Barrel") == 0 && strcmp(b.props[1].cat, "Construction") == 0,
          "prop name and category survive");
    CHECK(b.props[0].flags == BUILD_FROZEN && b.props[0].balloons == 1 && b.props[0].tint == 0xFF112233u,
          "prop flags, balloons and tint survive");
    CHECK(b.joints[0].a == 0 && b.joints[0].b == 1 && b.joints[0].active && near(b.joints[0].la.x, 1.0f),
          "joint survives");
    CHECK(b.forces[0].active && b.forces[0].body == 0 && near(b.forces[0].strength, 40000.0f),
          "force survives");
    CHECK(b.devices[0].body == 1 && b.devices[0].target == 0 && b.devices[0].colour == 3 &&
              b.devices[0].effect == 2,
          "device survives");
    remove(path);

    // A missing file and a file without the magic line are refused.
    remove(path);
    CHECK(build_read_path(path, &b) != 0, "missing file fails");
    FILE *f = fopen(path, "w");
    if (f) {
        fprintf(f, "not a build\n");
        fclose(f);
    }
    CHECK(build_read_path(path, &b) != 0, "bad header fails");
    remove(path);

    if (g_fail) return 1;
    printf("PASS  build temp path read/write\n");
    return 0;
}
