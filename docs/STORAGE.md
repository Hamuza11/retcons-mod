# Storage: compressed game data and the 128 MB fitter (1.19.0)

Hamada's Mod keeps game data compressed on the Memory Stick. From 1.18.0 the converter packs data
with LZMA (`RPKX`), which is much smaller than the zlib containers (`RPKZ`) of 1.17.0. The engine
still reads raw files, 1.17.0 `RPKZ` files and the new `RPKX` files. Data from 1.16.0 or 1.17.0 can
be upgraded in place without converting the maps again.

The `fitdata` command builds a new, playable data folder that fits a size budget (128 MB by
default). It uses the `.low` files when present, keeps the primary packs and as many maps as fit, and
repacks them with LZMA. Lossless compression alone cannot fit all 2.85 GB of full-detail data into
128 MB; `fitdata` decides what to keep and reports what it leaves out. Real results depend on your
data: run `storage` on the fitted folder to see its exact size.

## What is compressed

| Data | Files | How |
|---|---|---|
| Maps, map prop packs, prop packs, NPCs, viewmodels, node graphs, UI | `.pmap`, maps' own `.ppak`, `props.ppak`/`props.low.ppak`, `npcs*.pnpc`, `vmodels*.pvmd`, `.pnav`, `ui.pak` | The whole file is one `RPKX` container (or `RPKZ`, or raw, whichever is smallest) |
| Sounds | `sounds.psnd`, `sounds.low.psnd` (`PSN2`) | Raw name/offset/size table, then a packed (or raw) PCM blob per sound, read on demand |
| Extra props' models | `props_x.ppak`, `props_x.low.ppak` + `props_x.idx` | Each model blob is packed separately, 64-byte aligned, and read on demand |
| Extra props' spawn icons | `props_x.icons` (`PXI2`) | Raw offset/size table, then a packed (or raw) icon per model |
| Map thumbnails | `thumbs.pak` (`PTH2`) | Raw name/offset/size table, then a packed (or raw) thumbnail per map |

`props_x.idx` stays raw. The `PXI2`, `PTH2` and `PSN2` tables also stay raw because the engine reads
them with `pak_read_range`; only the icon, thumbnail and sound blobs inside them are packed.

### Sound packs (`PSN2`)

1.18.0 sound packs keep only the sound index in RAM. Each sound's PCM is a separate packed blob on
the Memory Stick and is loaded the first time that sound plays.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `PSN2` |
| 4 | 4 | version (1) |
| 8 | 4 | sound count |
| 12 | 4 | sample rate in Hz |
| 16 | 4 | entry table offset (32) |
| 20 | 4 | data offset |
| 24 | 8 | reserved (0) |

Each entry is 40 bytes: name (24 bytes, NUL padded), blob offset from the file start, stored blob
size, sample count, flags (0). Blobs are 16-byte aligned and use `RPKX`, `RPKZ` or raw, whichever is
smallest. The engine reads and unpacks a blob straight into its sound cache. Active voices stay in the
cache; the least-recently-used sounds that are not playing are dropped. The cache budget is 1 MB on
32 MB systems (PSP-1000) and 2 MB on 64 MB systems (PSP-2000/3000); it can go over the budget for a
moment when every loaded sound is playing. Before a map loads, the cache frees every sound that is
not still playing, so the map can use that RAM.

`pakpack.shrink_bytes`, `packdata` and `fitdata` leave `PSN2` files as they are: their blobs are
already packed one by one. Old whole-file `PSND` sounds still load, but they load all at once into RAM;
rebuild the sounds with the converter to get `PSN2`.

### RPKX container (LZMA)

All integers are little-endian.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `RPKX` |
| 4 | 4 | unpacked size in bytes |
| 8 | 4 | CRC-32 (zlib) of the unpacked bytes |
| 12 | 4 | flags (0) |
| 16 | 5 | LZMA1 properties: lc/lp/pb byte, then dictionary size (u32) |
| 21 | 3 | reserved (0) |
| 24 | ... | raw LZMA1 stream, ending with an end marker |

A file that would not get smaller stays raw. `tools/bspconv/pakpack.py` writes `RPKX` (LZMA1,
`lc=3`, `lp=0`, `pb=2`, preset 9 extreme, dictionary up to 16 MB) and keeps `RPKZ` when zlib is
smaller on a tiny blob. `psp/src/pakz.c` reads both; the LZMA decoder is the public-domain LZMA SDK
in `psp/src/lzma/`. Keep the two sides in sync.

The engine decodes an `RPKX` stream straight into the destination buffer and uses that buffer as
the LZMA dictionary: peak RAM while loading is the unpacked size plus a 16 KB input buffer and about
20 KB of probability tables, with no separate dictionary allocation. It checks the unpacked size,
CRC-32 and stream end; cut or damaged files are rejected. The LZMA CRC-32 is computed while decoding,
so the output is not read a second time. `RPKZ` files use zlib with a 16 KB input buffer and the
same checks. Packed extra-prop blocks, icons and thumbnails stream straight from the Memory Stick
into their destination buffers too, without a compressed copy in RAM.

### RPKZ container (zlib, 1.17.0)

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `RPKZ` |
| 4 | 4 | unpacked size in bytes |
| 8 | 4 | CRC-32 (zlib) of the unpacked bytes |
| 12 | 4 | flags (0) |
| 16 | ... | zlib stream (RFC 1950) |

The 1.18.0 engine still reads `RPKZ` files and blocks, and `packdata` upgrades them to `RPKX` when
that makes them smaller. Older engines cannot read `RPKX`.

### PXI2 icons and PTH2 thumbnails

Both layouts start with a 16-byte header: 4-byte magic, `u32 count`, two reserved `u32`s.

- `PXI2` icons: `count` records of `{u32 offset, u32 stored size}`, then the icon blobs (packed or
  raw).
- `PTH2` thumbnails: `count` records of `{char map[32], u32 offset, u32 stored size}`, then the
  thumbnail blobs (packed or raw).

The engine reads the old `PXIC` icons and `PTHB` thumbnails too.

## Upgrading data you already have

Data from 1.16.0 (raw) or 1.17.0 (`RPKZ`) can be repacked in place. Maps are not converted again.
Run from the `retcons-mod` folder:

```bash
bash tools/bspconv.sh packdata --dry-run   # show what would be saved; writes nothing
bash tools/bspconv.sh packdata             # upgrade psp/data in place to the hardest codec
bash tools/bspconv.sh storage              # size on the card, uncompressed size, % saved
```

Add `--data PATH` to use another data folder, such as a release folder's
`PSP/GAME/HamadasMod/data`. `packdata` and `storage` refuse the game folder itself and tell you to
use its `data` folder.

`packdata` replaces each file through a temporary file, keeps the unpacked contents intact, and is
safe to run more than once: a second run reports `0% less`, changes no file and prints
`0 file(s)/blob(s) compressed`. Whole files, extra-prop blobs, icons and thumbnails are all
upgraded. Converter output is already packed, so `packdata` is only needed for old data. Keep a copy
of old data if you may run a pre-1.18.0 engine: older engines cannot read `RPKX`, while 1.18.0 reads
raw, `RPKZ` and `RPKX`. The game data version is now 4 (`GAME_DATA_VERSION` in `psp/src/version.h`),
so 1.19.0 releases tell PSPs with older data to update their data on the PC. Data version 4 adds PMAP v7
maps with spatially ordered visibility bits (`PVSM`); reconvert maps with the current converter. Older
v5/v6 maps still load, but engines before 1.19.0 cannot read v7 maps.

`storage` lists groups of data and shows, for each group, the bytes on the card, the uncompressed
size and the percentage saved. Each `packdata` row shows the size on the card before and after that
run.

## Fitting the primary data in 128 MB

`fitdata` writes a new playable data folder under a size budget. It never changes the source
folder. Run `packdata` first if the source is old data; files that are already `RPKX` are copied
without compressing them again, so the fitter is much faster that way.

From the `retcons-mod` folder, in Ubuntu:

```bash
bash tools/bspconv.sh packdata
bash tools/bspconv.sh fitdata --out "$PWD/psp/data_128mb" --budget-mb 128
bash tools/bspconv.sh storage --data psp/data_128mb
```

`--out` must be a new folder or an empty one, outside the source data folder. `--budget-mb` defaults
to 128. `psp/data_128mb` is the data folder itself: to play it, copy `psp/EBOOT.PBP` next to it
(that is, into the folder that contains `data_128mb`, or rename `data_128mb` to `data` inside a new
game folder).

What the fitted folder keeps, in order of priority:

1. **UI and support files:** `ui.pak`, `thumbs.pak` (repacked so the `PTH2` table stays readable),
   Lua addons, lists and configs. Saves are left out. The full-detail core files are not kept when a
   `.low` file exists.
2. **Core packs:** one copy of `props`, `npcs`, `sounds` and `vmodels`, using `props.low.ppak`,
   `npcs.low.pnpc`, `sounds.low.psnd` and `vmodels.low.pvmd` when present. If these plus the UI and
   support files need more than the budget, `fitdata` stops with an error.
3. **GMod's maps:** `gm_construct`, `gm_flatgrass`, `gm_bigcity`, `gm_construct_13`, then other
   `gm_*` maps. Each map uses the `.low.pmap` and `.low.ppak` when they exist, plus its `.pnav` node
   graph.
4. **Extra props (optional):** with `--with-extras`, the `.low` extra-prop pack, `props_x.idx`
   and `props_x.icons` are added as one unit if they fit. The index keeps only the `.low` offsets;
   icons are packed inside the `PXI2` table. Without `--with-extras`, no extra-prop files are copied.
5. **Other maps:** in `tools/maps.txt` order (then alphabetical), as many as fit. Each map is
   all-or-nothing. Maps that do not fit are listed as skipped by the report.

Every selected whole file is repacked with LZMA when that makes it smaller. `props_x.low.ppak`
blobs, icons, thumbnails and `PSN2` sound blobs are packed inside their normal layouts, not as one
whole file.

The fitter prints the size of each part, the total on the card and how many maps were left out. Real
sizes depend on your converted data. The uncompressed full-detail data is about 2.85 GB; the fitter
does not make that fit in 128 MB losslessly. It keeps only one copy of each file and as many maps as
the budget allows.

## Using the low files

The `.low` files use the low-detail settings for the PSP-1000 (32 MB): smaller map textures, coarser
map tessellation and lighting, lower model LODs and triangle budgets, fewer animation frames and no
ragdoll-only characters. Sounds stay 44.1 kHz in `PSN2` and load from the card on demand, so they use
little RAM. Reconvert the data to rebuild the `.low` files if they were made with full-detail settings.

Full files are optional: when the full file of a pair is missing, the engine falls back to the `.low`
file. To use only the `.low` copies (less space on the card and quicker copies), delete the full file
of each pair and keep the `.low` file:

- `maps/<map>.pmap` (keep `maps/<map>.low.pmap`), and `maps/<map>.ppak` when present (keep
  `maps/<map>.low.ppak`)
- `props.ppak` and `props_x.ppak` (keep `props.low.ppak` and `props_x.low.ppak`)
- `npcs.pnpc`, `sounds.psnd` and `vmodels.pvmd` (keep `npcs.low.pnpc`, `sounds.low.psnd` and
  `vmodels.low.pvmd`)

Keep `ui.pak`, `thumbs.pak`, `props_x.idx`, `props_x.icons`, every `<map>.pnav`, and the rest of the
`data` folder (Lua addons, saves, lists). With the full files gone, any PSP model runs from the `.low`
files. 1.18.0 fixed the fallback for sounds (`audio.c`) and viewmodels (`vmodel.c`) on full-detail
PSPs so low-only folders work there too. This fallback was checked in PPSSPP with synthetic data for
maps, prop packs, extra props and a fitted folder; the sound and viewmodel fallback uses the same
fixed switch.

## Converter rewrite outputs (2.0.0)

The converter now writes outputs through one pipeline for maps, props, extras, NPCs, view models,
sounds and UI packs. Existing PSP formats and public command names are unchanged.

- **Presets:** `convert`, `props`, `npcs`, `sounds`, `vmodels` and `workshop` take
  `--preset ultra-low|low|balanced|high` (`preview` accepts it too). `ultra-low` writes `.low` files,
  `low` keeps the old low-detail values, `balanced` writes full-detail files, and `high` keeps the old
  full-detail values. Legacy `--tier high|low|both` still works.
- **Manifests:** each build writes `<output>.manifest.json` (schema version 1) atomically beside its
  output. It lists source path, converter version, preset, hash, original and converted bytes, LOD,
  triangles, warnings and skipped assets. The printed summary reports total original size, converted
  size, savings and skipped count; skipped source bytes are listed separately and are not counted in
  the converted totals. Manifests and `.bspconv-cache.json` are PC-side build files: `fitdata`,
  `storage`, `make_release.sh` and `make_release.ps1` leave them out of fitted folders, size totals
  and release folders.
- **Cache:** `convert`, `props`, `npcs`, `sounds` and `vmodels` keep `.bspconv-cache.json` in the
  output folder. A build is skipped only when the input fingerprint matches and every recorded
  output, including the manifest, still has the same size and hash. A failed build never records an
  entry. `extras`, `ui` and `workshop` rebuild every time.
- **Map checks:** `map/validate.py` checks lump bounds and alignment, face/edge/texinfo/dispinfo and
  lightmap ranges, leaf clusters, topology, entity model indices and visibility rows. `map/pvs.py`
  verifies every coded PVS row against the source cluster visibility before the PMAP is written.
- **Atomic writes:** PMAP, pack, manifest, cache and preview writes go through a temporary file in
  the destination folder, then replace the target. `PmapWriter` validates sections before
  compression.
- **Source readers:** strict MDL, VVD, VTX, VTF, VMT, VPK, BSP-header and WAV readers reject truncated
  or out-of-range data. `source.audio.read_wav` is strict; `sounds.decode_wav` keeps the old
  `None`-on-unsupported wrapper.
- **Preview:** `tools/bspconv.sh preview <model.mdl> --arms <arms.mdl> -o sheet.png` draws idle, draw,
  fire and reload frames into one PNG with a software rasterizer (no GPU or PSP runtime needed).

These results are checked with synthetic fixtures only in this repository. Real Source/GMod assets,
real map sizes/PVS behavior, preview quality on real hands and PSP/PPSSPP memory/render checks are
unverified here.

## Checking a build

`python3 tools/tests/test_storage.py` (from the `retcons-mod` folder) tests the `RPKX` and `RPKZ`
packers, `PmapWriter`'s packed output, compaction of an old-format fixture, upgrading `RPKZ` data to
`RPKX`, a second run, the storage report, the 128 MB budget fitter and an incompressible file
staying raw. If a C compiler with zlib is installed, it also compiles `psp/src/pakz.c` and
`psp/src/lzma/LzmaDec.c` for the PC and checks that the engine decoders read Python-packed `RPKX`
and `RPKZ` data, handle short reads and reject wrong buffer sizes, cut streams and bad CRCs.

`python3 tools/tests/test_ram.py` (from the same folder) compiles the sound, thumbnail, HUD, map and
collision code for the PC with small stand-in PSP headers. It checks the sound cache clear (keeping
sounds that active voices use), thumbnail unload and reload, HUD canvas growth, VRAM texture packing
and the 16-bit brush stamp wrap. It needs a C compiler and no game data.

`python3 tools/tests/run_all.py` runs every converter test file in its own process; pass a name
fragment such as `preview` or `map` to run a subset. The new rewrite tests are `test_source_formats.py`
(strict VPK, BSP-header and WAV readers), `test_preview.py` (contact-sheet rendering and CLI),
`test_map_pipeline.py` (map split, BSP validation, PVS coding/verification and a synthetic end-to-end
map) and `test_build_report.py` (presets, manifest schema and summaries, atomic writes, cache and CLI
parsing).

`tools/tests/make_smoke_data.py OUT_DIR --font REGULAR.ttf --font-bold BOLD.ttf` writes a small
synthetic data folder with no Valve game data: one map, a core prop, two extra props, icons,
thumbnails and `ui.pak`, packed as `RPKX`/`PXI2`/`PTH2`. (`--raw` writes the old formats and
`--tier low` writes the `.low` files only.) The synthetic set went from 322 KB raw to 25 KB stored
with 1.18.0, against 30 KB with 1.17.0's zlib (16% smaller than 1.17.0). This tiny synthetic set is
not representative of real maps and props. Copy `psp/EBOOT.PBP` next to `OUT_DIR` and run it in
PPSSPP to exercise the loaders.

## Notes

- This repository has no game data. The sizes and percentages from `storage` and `fitdata` are for
  your own converted data.
- Converting maps now runs LZMA preset 9 extreme, which is slower on the PC than zlib. The PSP
  decoder uses little extra RAM, but unpacking is also slower than zlib; loading screens are the
  place where this shows.
- The network protocol is unchanged (15). 1.18.0 plays with 1.12.0–1.17.0. 1.18.0 reads raw,
  `RPKZ` and `RPKX` data, but older engines cannot read `RPKX`.
