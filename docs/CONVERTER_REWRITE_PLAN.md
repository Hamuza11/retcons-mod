# Asset converter rewrite plan

Status: implemented, with synthetic tests passing. The active converter commands use the strict
source readers, canonical mesh pipeline, materials/texture pipeline, split map builder, contact-sheet
preview, presets, manifests, build cache and atomic writers. Real Source/GMod assets and a PSP or
PPSSPP run were not available here, so real-asset quality, map size/RAM and on-device rendering
remain unverified. Old module names are kept as compatibility facades.

## Progress

Done and tested on synthetic fixtures:

- `source/` strict MDL (v44-v49), VVD (per-root-LOD fixup layout) and VTX (classic 25/27 and v49
  33/35 headers, per-LOD strict validation) readers. Bad input raises `SourceFormatError`.
- `model/load.py` validates every candidate LOD before selection; a corrupt LOD (including bad VTX
  strip data) is rejected on its own so fallback still works, and a model with no valid LOD raises
  a clear error.
- `viewmodel/` dedicated hand path: finest fingered arms LOD, separate low/high role budgets,
  protected hand triangle floors, strict arm-to-weapon bone merge (core bones need an exact match;
  `wrist`/`ulna` twist bones follow the matched forearm when the weapon skeleton lacks them),
  bind-matrix checks and no dropped or unposed arm vertices. `vmbuild.py` uses larger skin textures
  than weapon textures.
- `model/` canonical mesh pipeline: welded positions plus per-triangle corners (normal, UV, colour,
  up to three bone weights), material/body-part/LOD/bone-group data, strict validation
  (`validate_mesh`, `validate_model_meshes`), half-edge topology with winding-aware edges and the
  link condition, and a topology-safe simplifier. The simplifier locks open borders and rigid bone
  seams, rejects flips, degenerate or duplicate triangles and non-manifold collapses, interpolates
  UVs, normals, colours and all bone weights at the new point per triangle side, budgets connected
  parts with protected role floors and returns a per-part `SimplifyReport`. The strict loader builds
  canonical meshes per LOD, rejects a LOD that fails validation, and adapts to the legacy rigid
  `ModelMesh`/`StudioModel` contract.
- `source/vtf.py` and `source/vmt.py`: strict VTF reader (versions 7.0-7.5, all listed image formats,
mip/frame/face/slice bounds, resource offsets) and strict VMT KeyValues reader. `texture/` splits
colour transfer and CIE Lab, linear-light premultiplied resizing, linear mip chains, perceptual
alpha-aware palette quantisation to PSP T8 swizzled/CLUT output, and role/screen-area texture size
selection. `materials.py` resolves VMT patches, flags, tint and alpha, caches decoded textures by
VTF content hash, and records every missing/bad material and texture with its requester. Old
`vtf.py`, `pspimage.py` and material helpers stay as compatibility facades.
- `source/vpk.py`, `source/bsp.py` and `source/audio.py`: strict VPK v1/v2 directory and data-range
  checks, Source BSP v19-21 and GoldSrc v30 header/lump checks (including LZMA size checks), and
  strict WAV chunk/format/PCM/float/ADPCM decoding. `vpk.py`, `bsp.py`, `goldsrc.py` and `sounds.py`
  keep their public names and old `None`-on-unsupported WAV wrapper while using the strict readers.
- `preview.py`: software-rasterized contact sheet for idle, draw, fire and reload poses with merged
  arms, labelled placeholders for missing actions, and the `preview` CLI command.
- `map/` split: `pvs.py`, `validate.py`, `world.py` and `textures.py` behind the `convert.py`
  orchestrator. BSP validation checks lump bounds, indices, lightmap offsets, leaf clusters, topology,
  entity model indices and visibility rows. PVS rows are built over the spatial bit map and checked
  against the source cluster visibility before writing. PMAP v7 layout is unchanged.
- `config.py`, `report.py`, `cache.py`: presets `ultra-low`, `low`, `balanced`, `high`; atomic
  JSON manifest schema 1 (`<output>.manifest.json`) with per-asset sizes, hashes, LODs, warnings,
  skips and validated summary totals; whole-build content-hash cache (`.bspconv-cache.json`) that
  skips only when inputs and recorded outputs still match, keyed by converter source and absolute
  output paths. `PmapWriter` validates sections before compression. `convert`, `props`, `npcs`,
  `vmodels`, `sounds`, `extras`, `ui`, `workshop` and `packdata` use the report/cache and atomic
  writers where they produce outputs. Preview and the prop pack's idle view models use the same
  per-role weapon and arms budgets as the animated view-model pack; `workshop` accepts `--preset`,
  and `fitdata`, `storage` and the release scripts ignore PC-side manifests and cache files.
- Tests: `tools/tests/run_all.py` runs every test file. New coverage is in
  `test_source_formats.py`, `test_preview.py`, `test_map_pipeline.py`, `test_build_report.py` and
  `test_texture_pipeline.py`, along with the earlier reader, mesh and view-model tests.
- Placeholder fixtures: `tools/tests/make_smoke_data.py` still writes synthetic data (no Valve
  content), and `tools/tests/run_all.py` is the single test entry point.

Not verified here: real Source/GMod asset comparisons, real map sizes/PVS behavior, preview quality
on real hands, and PSP/PPSSPP memory or render checks. The acceptance gates for those need local
game files and a PSP or emulator; the build report records measured sizes when run locally.

## Goal

Replace `tools/bspconv/` with a new converter built around validated source readers, one shared mesh
pipeline and one shared material pipeline. The new converter must:

- End the shredded `.low` meshes on weapons, HL2 props and Portal 2 props.
- Make low-detail models keep their silhouette, including hands and fingers.
- Make first-person hands look correct in every weapon animation.
- Keep map, prop, NPC, sound and UI output readable by the current PSP engine.
- Report original and converted sizes for every asset.
- Keep copyrighted assets out of the repository and keep builds usable with placeholder data.

Local patches over the last few versions did not fix the root causes. This rewrite starts from the
file formats and works upward.

## What is wrong now

These are the defects the rewrite must remove, not patch around.

| Area | Current problem | Effect |
|---|---|---|
| VVD reading | `models.py` merges VVD fixup ranges from every LOD into one vertex table. | Wrong vertex order and wrong indices for models with fixups or more than one LOD. |
| VTX reading | The reader guesses 25/33-byte strip-group headers and keeps the best partial parse. Lower-LOD vertex IDs are checked against the wrong mesh range. | HL2 and Portal 2 props can select a bad LOD or read scrambled triangles. |
| LOD choice | Each LOD is chosen after a partial parse. A bad mesh can still leave a "valid" partial result. | Corrupt output is accepted instead of falling back. |
| Decimation | QEM works on a flat position array, locks seams and bones with special cases, and keeps old corners while moving positions. | Text seams stretch, fingers collapse, pieces separate, and meshes can fold through themselves. |
| Skin weights | A vertex follows only its strongest bone. | Joints and fingers crease, tear or jump during view-model animation. |
| View-model budget | Weapon and arms share 480 triangles. The weapon takes up to 60% first and the arms get what is left. | Two arms and two hands get about 190 triangles at most, often from a LOD that has already lost the fingers. |
| View-model arms | Arm bones attach by equal name or nearest named ancestor. Bad matches are dropped from weapons or left in bind pose for hands. | Missing arms, detached hands, wrong arm angle and stray unposed vertices. |
| View-model textures | Low tier shrinks skin and weapon textures to 64 px with a basic palette. | Faces of hands become flat coloured blobs on screen. |
| Materials and textures | Readers accept partial data; texture size is mostly one fixed limit per tier. | Missing or low-value textures and avoidable quality loss. |
| Map output | Low-detail cells and PVS ordering were patched into one large function. | Hard to validate, hard to measure, and regressions are hard to isolate. |
| Build pipeline | Each command has its own loop for loading, writing and error handling. | No cache, no manifest, no size report, and one bad asset can corrupt a pack. |

## Target architecture

Keep the public command names (`convert`, `props`, `npcs`, `vmodels`, `sounds`, `extras`, `ui`,
`workshop`, `packdata`, `storage`, `fitdata`) so current build scripts still work. Inside, split the
converter into small stages with explicit data contracts.

```text
tools/bspconv/
  cli.py              command line, presets, progress, exit codes
  config.py           quality presets and per-asset budgets
  source/             VPK, BSP, MDL, VVD, VTX, VTF, VMT, WAV/MP3, GMA, Steam paths
  model/              canonical mesh, LOD selection, simplification, skinning, validation
  texture/            decode, gamma-correct resize, mipmaps, palette, texture importance
  map/                world faces, lighting, static props, entities, collision, PVS
  viewmodel/          weapon + arms merge, bone map, pose bake, hand-aware budgets
  pack/               PMAP, PPAK, PNPC, PVMD, PNAV, PSND, UI, RPKX writers
  report.py           per-asset original/result sizes and validation summary
```

### 1. Source readers with hard contracts

Every reader takes a byte buffer and a path, checks magic, version and record size first, then
returns typed records. No reader may return a partial object when an offset or count is bad.

- MDL: one parser for studio header, bones, body parts, models, meshes, materials, skin families,
  sequences and flexes, with fields keyed by header version (v44 to v49).
- VVD: parse the fixup table per LOD, not as one list. Build the exact vertex array for the chosen
  LOD before any mesh lookup.
- VTX: read the version and record sizes from the header. Parse strip groups, strips and triangle
  lists with strict bounds checks. Resolve `origMeshVertID` through one explicit LOD map.
- Validate every mesh of a LOD before accepting it: table lengths match, every index is in range,
  every triangle has three different vertices, normals and positions are finite, and the LOD has at
  least one triangle. A failed LOD falls back to LOD 0, then to checked simplification.
- VTF/VMT: decode all supported versions and image formats; fail a material with a clear warning
  instead of silently using a fallback colour when the data is bad. Keep a flat-colour fallback only
  for a truly missing texture.
- VPK/BSP/GoldSrc: read headers by version, reject short lumps, and keep one content lookup path for
  GMod, installed Source games and Workshop folders.

Reader tests use small synthetic fixtures per layout. Real assets are optional local test inputs and
are never committed.

### 2. One canonical mesh pipeline

All models (props, extras, NPCs, view models, static props) use the same intermediate mesh:

- Vertices carry position, normal, UV, colour and up to three source bone weights.
- Triangles use corner indices, so UV seams and hard normals do not force duplicate positions or
  broken topology.
- Meshes keep material, body part, LOD and bone-group data.
- Every stage validates before the next stage starts.

LOD selection order:

1. Choose a valid authored LOD that fits the role's budget.
2. If no valid authored LOD fits, simplify from the best valid LOD.
3. If the input is damaged, try LOD 0. If that fails, skip the asset with a clear error.

Simplification uses half-edge topology, not an open triangle soup:

- Collapse only manifold edges with the link condition satisfied.
- Lock open borders, UV seams, hard-normal seams, material borders and rigid bone borders when the
  simplifier cannot preserve both sides.
- Reject any collapse that flips a triangle, creates a non-manifold edge or changes a piece's sign.
- Interpolate UVs, normals and all bone weights at the new point; do not keep old corner values on a
  moved vertex.
- Budget by connected part and by role. A hand, wheel, spool or eye gets a protected share; small
  dense parts cannot take the main shape's budget.
- Validate the result: index range, finite values, no zero-area or duplicate triangles, expected
  material count, and a report for every connected part that lost more than its share.

### 3. First-person weapons and hands

Hands need their own path. Generic prop simplification must not touch them.

1. Load the weapon and `c_arms_citizen` meshes from the finest LOD that still has fingers.
2. Build a bone merge map from the weapon skeleton and the arms skeleton. Check bind-pose matrices.
   A missing required arm bone is an error; do not drop triangles or leave vertices in bind pose.
3. Pose weapon and arms in the merged skeleton, then bake each animation frame. Keep the existing
   rigid-bone PVMD contract for now, but split vertices by dominant bone and enforce a seam between
   bone groups. A later engine change can add two-weight blending without changing this converter
   interface.
4. Give arms and hands their own fixed budget, separate from the weapon body. Keep both hands above a
   measured minimum triangle count. If the current 480-triangle shared cap cannot hold a readable
   weapon and two hands, raise the low-tier view-model cap instead of cutting fingers.
5. Keep the skin material at a higher texture size than the weapon body. Hands fill a large part of
   the screen and need clear skin shading.
6. Validate view models before writing: no unposed vertices, both hands present, fingers have their
   own bones where the source has them, every vertex bone is in the palette, and every animation
   frame has a complete palette.
7. Add a preview tool that renders idle, draw, fire and reload frames from the converted mesh to a
   contact sheet. Use it to compare against the Source reference before a tier is accepted.

### 4. Textures and materials

- Decode VTF in its own module; keep sampling, alpha and gamma separate from palette work.
- Resize and build mipmaps in linear light, then convert to the PSP palette format.
- Use perceptual palette quantisation with alpha-aware error, not a fixed colour cube.
- Choose texture size by role and screen area: view-model hands and faces get more space than a
  distant prop; large map materials get priority over small repeated trim.
- Resolve VMT patches, `$basetexture`, `$translucent`, `$alphatest`, `$nocull`, colour and alpha in
  one loader. Cache decoded textures by content hash.
- Report every missing material and texture with the model or map that asked for it.

### 5. Maps

Keep the current PMAP layout and writer rules, including PMAP v7's required `PVSM` section.

- Separate world face building, lighting, static props, entities, collision and PVS into modules.
- Validate BSP lump sizes, face indices, lightmap offsets, leaf clusters and entity model indices.
- Keep HDR/LDR fallback, displacement stitching and global-grid face splitting.
- Build PVS rows over a stable batch order, store the spatial bit map in `PVSM`, and test that every
  row's set bits decode to the same visible batches as the source cluster set.
- Test low-detail cell and grid settings by file size, load RAM and in-game screenshot quality.
- Keep all existing v5/v6/v7 map loading in the engine. A format bump needs a separate compatibility
  note and data-version update.

### 6. Packs, presets and reports

- One packer writes each format once and validates sections before compression.
- Presets: Ultra Low, Low, Balanced and High. Each preset sets texture size, triangle budget,
  animation rate and map cell/grid limits in one place, with per-role overrides.
- Each build writes a manifest: source path, converter version, preset, hash, original bytes,
  converted bytes, LOD used, triangle count, warnings and skipped assets.
- Use content hashes for incremental builds and write outputs atomically. A failed asset never leaves
  a half-written pack.
- Print a final summary with total original size, total converted size, savings and skipped assets.
- Keep placeholder fixtures so `rebuild_all.sh` still checks the pipeline without game installs.

## Issue-to-fix map

| Issue from this chat | Fix in the rewrite | Proof |
|---|---|---|
| `.low` weapon, HL2 and Portal 2 meshes are shredded | Strict per-version MDL/VVD/VTX readers; per-LOD fixups; all-mesh LOD validation; safe fallback | Unit fixtures for each layout and index/bounds checks on every output |
| Portal 2 MDL v49 and HL2 VTX layouts fail | Dispatch on header version and record size, no guessed partial parse | v44, v48 and v49 fixture suite |
| Low-detail models lose shape | Topology-safe simplification, protected parts, attribute interpolation | Per-part triangle and silhouette checks |
| Low-detail hands are terrible | Separate arm/hand budget, finest fingered LOD, checked bone merge, skin texture priority | Rendered contact sheet and hand-bone checks |
| Hands detach or stay unposed | Fail on missing bone match; merge and pose both skeletons before bake | View-model completeness tests |
| Low-detail view models have too few triangles | Role budget independent of weapon body; raise cap if measurement requires | Size and budget report |
| Textures and materials lose quality or go missing | All-format decode, linear mips, perceptual palette, content-hash cache, explicit warnings | Texture decode tests and missing-asset report |
| Low/Workshop maps are too big | Validated PVS, spatial `PVSM`, measured low-tier cell/grid settings | Map size, RAM and PVS equality tests |
| Converter output is hard to trust | Atomic writes, manifests, validators, size report, per-asset isolation | Repeatable build report |
| Old assets fail after a rebuild | Compatibility adapter for current PSP pack formats | Load old data and new data in host tests |

## Delivery phases

Each phase ends with tests and a short report. No phase is accepted on synthetic tests alone when a
real asset sample is available.

1. **Freeze and harness.** Done on synthetic tests: manifest schema/validators and `run_all.py` test
   entry point are in place.
2. **Source readers.** Done with strict MDL, VVD, VTX, VTF, VMT, BSP, VPK and WAV readers and
   truncated-input tests.
3. **Mesh core.** Done on synthetic tests: canonical mesh, topology-safe simplifier, LOD validator
   and per-part budgets are used by props, NPCs and view models.
4. **View models and hands.** Done on synthetic tests: separate path, bone merge, animation bake and
   contact-sheet preview. Real PSP/PPSSPP tuning is unverified.
5. **Materials and textures.** Done on synthetic tests: decode, mip, palette, importance and
   content-hash cache. Real texture-total measurements are unverified.
6. **Maps.** Done on synthetic tests: split map modules, strict validation and PVS checks. Real map
   size/RAM measurements are unverified.
7. **Packers and CLI.** Done: presets, manifest, cache, atomic writes and size report while keeping
   the old commands, `--tier` behavior and PSP formats.
8. **Cutover.** Active command paths use the new pipeline; old module names remain as compatibility
   facades instead of being deleted. README, STORAGE and CHANGELOG are updated. Real old-vs-new
   asset comparison was not possible here.

## Acceptance gates

The rewrite is done only when all of these pass:

- No converted mesh has an out-of-range index, a degenerate triangle or a non-finite value.
- Every accepted embedded LOD passes the full mesh check; a broken LOD falls back without corrupt
  output.
- Low-detail props, HL2 props, Portal 2 props, view models and ragdolls all load and render without
  scrambled triangles on a PSP-1000 or an emulator set to PSP-1000 memory limits.
- Every view model has both hands, all finger bones from its chosen LOD and no unposed vertices.
- Preview images show readable hands in idle, draw, fire and reload poses.
- Old PMAP v5/v6 and current v7 maps still load. New maps pass the PVS equality test.
- `gm_bigcity.low.pmap` and the largest Workshop maps fit the low-detail size and RAM limits after
  measurement.
- A full build reports original and converted sizes and lists every skipped asset.
- The full build runs on a normal Ubuntu install with only Garry's Mod, skips missing games cleanly,
  and still completes with placeholder fixtures.
- Existing converter tests and new reader, mesh, view-model, texture and map tests pass.

## Limits

The repository has no Valve assets and no PSP runtime. Real geometry and hand checks need local game
files and a PSP or PPSSPP run. The rewrite must keep those inputs outside Git and record results in
the build report instead of claiming unmeasured quality.
