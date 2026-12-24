// Host test for the 16-bit brush stamp wrap in psp/src/collision.c.
// Builds a tiny map whose leaf holds one brush and traces through it across a stamp wrap.
#include <stdio.h>
#include <string.h>

#include "collision.h"
#include "map.h"
#include "pmap_format.h"
#include "vec.h"

// collision.c's point functions reference this map helper; the trace test does not use them.
int map_point_leaf(const Map *m, const ScePspFVector3 *p) {
    (void)m;
    (void)p;
    return 0;
}

static int g_fail;
#define CHECK(cond, msg)                                                               \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL line %d: %s\n", __LINE__, msg);                   \
            g_fail = 1;                                                                \
        }                                                                              \
    } while (0)

static PmapPlane g_planes[2] = {
    {1.0f, 0.0f, 0.0f, 0.0f},  // node splitter at x = 0
    {1.0f, 0.0f, 0.0f, 10.0f}, // brush face: inside is x <= 10
};
static PmapNode g_nodes[1] = {{0, {-1, -1}}};
static PmapLeaf g_leafs[1] = {{-1, 0, 0, 1, 0, 0}};
static uint32_t g_leaf_brushes[1] = {0};
static PmapBrush g_brushes[1] = {{0, 1, PMAP_CONTENTS_SOLID}};
static uint32_t g_brush_sides[1] = {1}; // plane 1

static void setup_map(Map *m, uint16_t *stamps, int nstamps) {
    memset(m, 0, sizeof(*m));
    memset(stamps, 0, (size_t)nstamps * sizeof(uint16_t));
    m->num_nodes = 1;
    m->nodes = g_nodes;
    m->planes = g_planes;
    m->num_leafs = 1;
    m->leafs = g_leafs;
    m->num_brushes = nstamps;
    m->brushes = g_brushes;
    m->brush_sides = g_brush_sides;
    m->leaf_brushes = g_leaf_brushes;
    m->brush_check = stamps;
}

static void trace_through(Map *m, Trace *tr) {
    cm_trace(m, v3(20.0f, 0.0f, 0.0f), v3(0.0f, 0.0f, 0.0f), v3(0, 0, 0), v3(0, 0, 0), PMAP_CONTENTS_SOLID, NULL, 0, tr);
    CHECK(tr->hit == TRACE_HIT_WORLD, "trace hits the brush");
    CHECK(tr->fraction > 0.49f && tr->fraction < 0.50f, "trace fraction at x = 10");
    CHECK(tr->normal.x > 0.99f, "hit normal faces +X");
}

int main(void) {
    Map m;
    uint16_t stamps[2];

    // First trace from stamp 0 starts at 1.
    setup_map(&m, stamps, 2);
    Trace tr;
    trace_through(&m, &tr);
    CHECK(m.check_count == 1 && stamps[0] == 1, "first trace uses stamp 1");
    CHECK(m.brush_check[0] == 1 && m.brush_check[1] == 0, "visited brush stamped");

    // Normal increment keeps stale stamps of other brushes.
    stamps[1] = 42;
    m.check_count = 10;
    trace_through(&m, &tr);
    CHECK(m.check_count == 11 && stamps[0] == 11 && stamps[1] == 42, "normal stamp increment");

    // Count reaches 65535 without wrapping.
    setup_map(&m, stamps, 2);
    m.check_count = 65534;
    stamps[1] = 1234;
    trace_through(&m, &tr);
    CHECK(m.check_count == 65535 && stamps[0] == 65535 && stamps[1] == 1234, "stamp 65535 keeps other stamps");

    // Wrap: 65535 + 1 becomes 0, so the stamps are cleared and the count restarts at 1.
    // g.brush_check[0] holds 1 (the value the post-wrap trace will use): without the clear it
    // would be treated as already tested and the trace would miss the brush.
    setup_map(&m, stamps, 2);
    m.check_count = 65535;
    stamps[0] = 1;
    stamps[1] = 1;
    trace_through(&m, &tr);
    CHECK(m.check_count == 1, "wrap restarts the stamp at 1");
    CHECK(stamps[0] == 1, "visited brush stamped after wrap");
    CHECK(stamps[1] == 0, "wrap clears every brush stamp");
    CHECK(tr.hit == TRACE_HIT_WORLD && tr.fraction > 0.49f && tr.fraction < 0.50f,
          "wrapped trace still tests the brush");

    if (g_fail) return 1;
    printf("PASS  brush stamp wrap (16-bit counter, full clear, restart at 1)\n");
    return 0;
}
