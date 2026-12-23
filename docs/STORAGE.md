# Storage: compressed game data (1.17.0)

Retcon's Mod 1.17.0 keeps game data compressed with zlib on the Memory Stick. The converter writes
compressed files by default, so a normal build (`tools/rebuild_all.sh`, `extras`, `ui`, and the
rest) already makes them. Data converted by 1.16.0 or earlier can be compacted in place without
converting the maps again. The 1.17.0 engine reads both the new and the old formats.

## What is compressed

| Data | Files | How |
|---|---|---|
| Maps, map prop packs, prop packs, NPCs, sounds, viewmodels, node graphs, UI | `.pmap`, maps' own `.ppak`, `props.ppak`/`props.low.ppak`, `npcs*.pnpc`, `sounds*.psnd`, `vmodels*.pvmd`, `.pnav`, `ui.pak` | The whole file is one RPKZ container (or stays raw when packing would not make it smaller) |
| Extra props' models | `props_x.ppak`, `props_x.low.ppak` + `props_x.idx` | Each model blob is packed separately, 64-byte aligned, and read on demand |
| Extra props' spawn icons | `props_x.icons` (`PXI2`) | Offset/size table, then a packed (or raw) icon per model |
| Map thumbnails | `thumbs.pak` (`PTH2`) | Name/offset/size table, then a packed (or raw) thumbnail per map |

`props_x.idx` is an index and stays raw.

### RPKZ container

All integers are little-endian.

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `RPKZ` |
| 4 | 4 | unpacked size in bytes |
| 8 | 4 | CRC-32 (zlib) of the unpacked bytes |
| 12 | 4 | flags (0) |
| 16 | ... | zlib stream (RFC 1950) of the unpacked bytes |

A file that would not get smaller by packing stays raw (no `RPKZ` header). The converter uses zlib
level 9. `tools/bspconv/pakpack.py` writes the format; `psp/src/pakz.c` reads it. Keep the two in
sync.

The engine unpacks whole files in one pass with a 4 KB input buffer. Peak RAM while loading is the
unpacked size plus 4 KB, and the loaded bytes are the same as the old raw file, so packed maps and
packs take the same RAM as before. The engine checks the size and CRC-32; cut or damaged packed
files are rejected.

### PXI2 icons and PTH2 thumbnails

Both layouts start with a 16-byte header: 4-byte magic, `u32 count`, two reserved `u32`s.

- `PXI2` icons: `count` records of `{u32 offset, u32 stored size}`, then the icon blobs (packed or
  raw).
- `PTH2` thumbnails: `count` records of `{char map[32], u32 offset, u32 stored size}`, then the
  thumbnail blobs (packed or raw).

The engine reads the old `PXIC` icons and `PTHB` thumbnails too.

## Compacting data you already have

Data from 1.16.0 or earlier can be compacted in place. Maps are not converted again; each old-format
file is replaced by its packed version. Run from the `retcons-mod` folder:

```bash
bash tools/bspconv.sh packdata --dry-run   # show what would be saved; writes nothing
bash tools/bspconv.sh packdata             # compact psp/data in place
bash tools/bspconv.sh storage              # size on the card, uncompressed size, % saved
```

Add `--data PATH` to use another data folder, such as a release folder's
`PSP/GAME/RetconsMod/data`. `packdata` and `storage` refuse the game folder itself and tell you to
use its `data` folder.

`packdata` replaces each file through a temporary file, keeps the unpacked contents intact, and is
safe to run more than once: a second run reports `0% less`, changes no file and prints
`0 file(s)/blob(s) compressed`. Converter output is already packed, so `packdata` is only needed for
old data. Keep a copy of old data if you may run a pre-1.17.0 engine: older engines cannot read
packed files, while 1.17.0 reads both. The game data version is now 2 (`GAME_DATA_VERSION` in
`psp/src/version.h`), so 1.17.0 releases tell PSPs with older data to update their data on the PC.

`storage` lists groups of data and shows, for each group, the bytes on the card, the uncompressed
size and the percentage saved. Each `packdata` row shows the size on the card before and after that
run.

## Using only low-detail files

Full-detail files are optional: when the full-detail file of a pair is missing, the engine falls
back to the low-detail file. To use only low-detail data (less space on the card and quicker
copies, at PSP-1000 detail), delete the full-detail file of each pair and keep the `.low` file:

- `maps/<map>.pmap` (keep `maps/<map>.low.pmap`), and `maps/<map>.ppak` when present (keep
  `maps/<map>.low.ppak`)
- `props.ppak` and `props_x.ppak` (keep `props.low.ppak` and `props_x.low.ppak`)
- `npcs.pnpc`, `sounds.psnd` and `vmodels.pvmd` (keep `npcs.low.pnpc`, `sounds.low.psnd` and
  `vmodels.low.pvmd`)

Keep `ui.pak`, `thumbs.pak`, `props_x.idx`, `props_x.icons`, every `<map>.pnav`, and the rest of the
`data` folder (Lua addons, saves, lists). With the full-detail files gone, any PSP model runs at low
detail. This fallback was checked in PPSSPP with synthetic data for maps, prop packs and extra
props; the other pairs use the same fallback in `proplib.c`, `npc.c`, `audio.c` and `vmodel.c`.

## Checking a build

`python3 tools/tests/test_storage.py` (from the `retcons-mod` folder) tests the RPKZ packer,
`PmapWriter`'s packed output, compaction of an old-format fixture, a second run, the storage report
and an incompressible file staying raw. If a C compiler with zlib is installed, it also compiles
`psp/src/pakz.c` for the PC and checks that the engine decoder reads Python-packed data, handles
short reads and rejects wrong buffer sizes, cut streams and bad CRCs.

`tools/tests/make_smoke_data.py OUT_DIR --font REGULAR.ttf --font-bold BOLD.ttf` writes a small
synthetic data folder with no Valve game data: one map, a core prop, two extra props, icons,
thumbnails and `ui.pak`. `--raw` writes the old formats and `--tier low` writes low-detail files
only. Copy `psp/EBOOT.PBP` next to `OUT_DIR` and run it in PPSSPP to exercise the loaders.

## Notes

- This repository has no game data. The sizes and percentages from `storage` are for your own
  converted data; the synthetic test data is not representative of real maps and props.
- The network protocol is unchanged (15). 1.17.0 plays with 1.12.0–1.16.0. 1.17.0 reads old data,
  but older engines cannot read packed data.
