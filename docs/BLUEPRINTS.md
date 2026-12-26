# Blueprint sharing (Build Together, 2.0)

This page defines how a blueprint moves between a client and the host. It applies to network protocol 18.

## One canonical blueprint payload

A blueprint has the same text format as a saved build in `data/saves/<name>.build`:

```
PSPSANDBOX BUILD 1
map <map name>
origin <x> <y> <z> <yaw>
prop <tint> <mass> <flags> <balloons> <pos x y z> <rot x y z w> <category>|<name>
joint ...     (welds, ropes, ball sockets, elastics, sliders, wheels, hydraulics, winches)
force ...     (thrusters and hoverballs)
device ...    (lamps, lights, buttons and emitters)
```

The helpers `build_write_path()` and `build_read_path()` in `psp/src/builds.c` read and write this format at an exact
path. Blueprint transfers use temporary files, not new binary structures, so the PSP engine and a Linux dedicated
server handle the same bytes the same way. A copy is limited to 128 KiB of text (`BP_NET_MAX`).

The host is the authority. A client never simulates a blueprint placement itself.

## Capture: host to client

1. With the Blueprint tool and no active copy, the client presses R on a spawned prop.
2. The client sends `CMD_BLUEPRINT_CAPTURE` in its ordered command list (`NetCmd`). It names the aimed body and
   includes the client's yaw. Commands stay in the list until the host's player snapshot acknowledges them.
3. The host captures that prop and every spawned prop linked to it by active joints. It uses the host's real
   physics state and the client's yaw. The capture is written to `data/bp_host_<slot>.tmp` with
   `build_write_path()`.
4. The host gives this copy a transfer id (`bp_id`) and stores its byte length and the file for that player slot.
   The previous cached copy of that player is replaced, and any upload in progress from that player is dropped.
5. The host answers chunk requests for that copy. It never broadcasts the blueprint to other players.
6. When all chunks have arrived, the client reads the file into its own Build, removes the temporary file, and
   shows the normal placement preview.

## Upload: client saved blueprint to host

1. On a client, Pause menu > Saves lists the saved builds on that PSP. With no active blueprint preview and no
   other transfer in progress, pressing X on a save sends it to the host as a blueprint. The file stays open
   while its chunks are sent.
2. The client reads the saved Build text from `data/saves/<name>.build` directly. It checks the file size and
   parses it with `build_read()` before sending anything. The file must be 1 to 131072 bytes.
3. The client sends `PK_BLUEPRINT_UP` chunks carrying its own upload id, total bytes, chunk count, chunk number
   and Build text. It starts with chunk 0, without a separate start command.
4. The host uses the client's slot. Chunk 0 with a new upload id starts or restarts `data/bp_up_<slot>.tmp`
   (empty file). Each chunk is written at offset `index * 1024`.
5. The host answers every accepted or repeated chunk with a `PK_BLUEPRINT` upload-ack message. A chunk that is
   ahead of the next expected one is ignored, so the client repeats the missing chunk. A chunk already written
   is acknowledged again without writing it twice.
6. After the last chunk, the host reads the temporary file with `build_read_path()`. A damaged or empty Build
   text gets an error message and the upload is dropped; the previous cached blueprint, if any, stays. A valid
   Build is written in canonical form to `data/bp_host_<slot>.tmp`, the upload temporary file is removed, and
   the host gives the copy a new placement transfer id. It answers with an upload-done message naming the
   client's upload id and the new placement id. If that done message is lost, a repeated last chunk gets the
   done message again.
7. The client closes its local file, makes the parsed Build its active blueprint, and switches to the Tool Gun's
   Blueprint tool. R then uses the normal placement request below. Square can save a fresh local copy, and
   Circle cancels the preview as usual.

## Packets

Both directions use the same datagram layout. The whole packet fits one datagram.

| Field | Size | Meaning |
|---|---:|---|
| `h` | 4 bytes | `NetHeader`: magic, packet type, slot, protocol version |
| `id` | 4 bytes | host transfer id, upload id, or message id (see each packet) |
| `total` | 4 bytes | total Build text bytes, or a placement id (see each packet) |
| `index` | 2 bytes | chunk number, starting at 0 |
| `count` | 2 bytes | total chunks: `ceil(total / 1024)` |
| `len` | 2 bytes | bytes of payload in `data` |
| `flags` | 2 bytes | `BP_FLAG_*` (0 for a data chunk) |
| `data` | up to 1024 bytes | blueprint text slice, or a short message |

### `PK_BLUEPRINT` (host to one client)

- `flags = 0`: one chunk of the host's cached copy. `id` is the placement transfer id, `total` is the cached text
  size, `index` and `count` are the chunk position, and `len` is `min(1024, total - index * 1024)`.
- `flags = 1` (`BP_FLAG_ERROR`): error text in `data`, `len` bytes. `id`, `total`, `index` and `count` are 0.
- `flags = 2` (`BP_FLAG_NOTICE`): result text after placement in `data`, `len` bytes. The id fields are 0.
- `flags = 4` (`BP_FLAG_UPLOAD_ACK`): the host accepted upload chunk `index`. `id` is the client's upload id,
  `total` is the total Build text bytes, `count` is the total chunks, and `len` is 0.
- `flags = 8` (`BP_FLAG_UPLOAD_DONE`): the upload is cached. `id` is the client's upload id, `total` is the new
  placement transfer id for `CMD_BLUEPRINT_PLACE`, and `index`, `count` and `len` are 0.
- `flags = 16` (`BP_FLAG_SHARES`): the host's shared blueprint list. `data` holds up to 8 `BpShareEntry`
  records (each 36 bytes: `id` 4, `bytes` 4, `props` 2, padding 2, `name` 24). `len` is the record bytes and
  `count` is the number of records. The id fields are 0.

### `PK_BLUEPRINT_UP` (client to host)

- `flags = 0`: one chunk of the client's saved blueprint. `id` is the client's upload id, `total` is the saved
  file size, `index` and `count` are the chunk position, and `len` is `min(1024, total - index * 1024)`.

## Reliable pull, one chunk at a time (capture)

UDP can drop packets, so the client pulls each chunk:

1. After capture, the client waits for chunk 0. The host sends chunk 0 as soon as it captures.
2. After receiving a valid chunk, the client writes it at offset `index * 1024` in `data/bp_recv.tmp` and asks for the
   next index with `CMD_BLUEPRINT_CHUNK`.
3. If the answer does not arrive in 0.6 seconds, the client asks again. Before the first chunk arrives it asks with
   transfer id 0, which tells the host to send chunk 0 of that player's latest copy. After the first chunk, the
   client names the transfer id and ignores chunks with any other id.
4. The client gives up after 12 seconds without progress and removes the temporary file. Circle also cancels a
   copy in progress.
5. The host reads each requested slice from its cached temporary file and sends one packet back. It checks that the
   transfer id belongs to that player and that the chunk number is in range.
6. After the last chunk, the client closes and reads `data/bp_recv.tmp` with `build_read_path()`, removes it, and
   makes the Build its active blueprint. Square can then save it locally as `Blueprint N` in `data/saves`.

The client requests only the next missing chunk. This keeps the client's network command queue small and makes a lost
chunk a simple repeat request.

## Reliable upload, one chunk at a time (client to host)

1. The client sends the current chunk immediately. If no matching upload-ack arrives in 0.6 seconds, it sends the
   same chunk again.
2. An upload-ack advances the client only when its upload id, total, count and chunk number match the current
   upload and chunk. Old ids and old chunk numbers are ignored.
3. The client gives up after 12 seconds without progress, removes its upload state and shows a timeout message.
   Circle, switching tools, leaving, or the game ending also cancels the upload.
4. The host accepts chunks for one upload at a time per player slot. Out-of-order chunks are ignored; repeated
   chunks are acknowledged again. Chunks never change an existing cached blueprint until the last chunk passes
   validation.
5. The host removes `data/bp_up_<slot>.tmp` after success, after an error, when a new upload starts, when the
   player leaves or is dropped, when a new capture starts, and when the game ends.

## Place: client to host

1. The client moves the preview and presses R. It computes the snapped origin and preview yaw locally, then sends
   `CMD_BLUEPRINT_PLACE` with its placement transfer id (`i0`) and origin/yaw (`f[0..3]`).
2. The host checks that the transfer id matches the copy cached for that player. It reads
   `data/bp_host_<slot>.tmp` with `build_read_path()` and calls `build_place()` while acting as that player.
3. The new props get that player as their owner, and a group Undo is added to that player's undo list. A client's
   Undo therefore removes the whole blueprint it placed.
4. The host sends the result as a `PK_BLUEPRINT` message: flag 2 (notice, such as `Loaded 3 props`) on success, or
   flag 1 (error, such as the prop limit message) on failure. The client shows the message and keeps the preview
   ready for another placement. Placement is never broadcast as a separate action; the normal body snapshots show
   the new props to everyone.

## Shared library: one blueprint for every client

The host keeps a shared library of up to 8 completed blueprints. Every finished capture (by the host or a
client) and every completed upload is added to it automatically. Files are `data/bp_share_0.tmp` through
`data/bp_share_7.tmp`; after 8 entries the next one replaces the oldest slot. Each entry gets a new id, a
16-bit prop count, and a label such as `PPSSPP2 #3` (the player's name and a number).

1. On a client, Pause menu > Build Together sends `CMD_BLUEPRINT_SHARES` and shows the host's list, or
   **No shared blueprints yet**. Square asks again; the client also asks again every 1 second (up to 4
   requests) if the list did not arrive.
2. Pressing X on an entry sends `CMD_BLUEPRINT_GET` with the entry id. The host copies that shared file into
   that player's cache (`data/bp_host_<slot>.tmp`), drops any upload in progress from that player, gives it a
   new placement transfer id, and sends chunk 0. The client then gets the normal preview and places it with R.
3. Shared entries stay until the game ends or the host replaces that library slot. They are not tied to the
   player who made them: any allowed client can take any entry.

## Build permissions and limits

The host controls client blueprint use in Pause menu > Build Together. The first row is **Client blueprint
access**:

- **Everyone** (default): every client may capture, upload, get a shared blueprint, place and download the build.
- **Chosen players**: only slots set to **Allowed** below the first row. A slot starts allowed; pressing X on a
  slot toggles it. This list is per connected slot and resets when the game starts.
- **Nobody**: no client may use any blueprint command or upload.

A blocked client gets the message **The host has blocked blueprints for you**. The host also applies these
limits:

- One placement can add at most 100 props (`BP_PLACE_MAX`).
- A client can place once every 0.5 seconds (`BP_PLACE_COOLDOWN`).
- A client can start an upload once every 2 seconds (`BP_UPLOAD_COOLDOWN`).

## Full build download: client saves the host's world

On a client, Pause menu > Saves has a top row, **+ Download host build**. Pressing X there sends
`CMD_BUILD_DOWNLOAD`, provided no blueprint preview or transfer is active. The host captures its whole
current build with `build_capture()`, writes it to the player's cache and sends it with the normal chunk
protocol (the client sets an internal `save_local` flag on the transfer). When all chunks arrive, the client
writes the result to `data/saves/Host Build 1.build`, then `Host Build 2.build` and so on, using
`build_next_free_name()`. It does not replace the client's active blueprint. The client can then load that
save locally in single player, or send it back to a host as an upload.

## Lifetime and current limits

- A host keeps one cached copy per player slot (`data/bp_host_1.tmp` through `bp_host_7.tmp`). A new capture, a
  completed upload, or a shared-library take replaces it. Leaving, dropping, a new join in that slot, or ending
  the game removes it.
- A host keeps one partial upload per player slot (`data/bp_up_1.tmp` through `bp_up_7.tmp`). It is removed on
  completion, error, replacement, leaving, dropping, a new join, or game end.
- The client uses one receive file (`data/bp_recv.tmp`). A new copy replaces it; cancellation, timeout, leaving, or
  ending the game removes it. A client upload reads its saved file directly and creates no temporary file.
- Blueprints work in Sandbox games only. Gamemode games reject the Blueprint commands and the client upload
  entry point.
- A client can capture from the host's world, upload a saved build from its own PSP, take a shared blueprint
  from the host's library, place any of them back into the host's world as that same player, and download the
  host's whole build to a local save. The host decides who is allowed.
- Network protocol is 18 because of the shared-library packets, access controls, `CMD_BUILD_DOWNLOAD`, and
  `PK_WORLD` (see below). Every player and the dedicated server must run a protocol-18 build to play together.

## Living worlds

The host or a single player sets the time of day and weather in Pause menu > World. The client sees the host's
state; it has no World row. The host sends `PK_WORLD` (hour, cycle flag, weather) immediately on a change and
then every 0.5 seconds. Weather values are 0 clear, 1 rain, 2 storm, 3 snow. Hour is 0 to 24. With the cycle on,
the hour advances one full day in 8 minutes (480 seconds).

The state is visual only on the PSP: sky, fog, a screen tint, rain streaks, snow flakes and storm flashes.
Gameplay rules do not change. Lua addons can read and set the same values with `game.GetWorldHour`,
`game.SetWorldHour`, `game.IsWorldCycle`, `game.SetWorldCycle`, `game.GetWeather` and `game.SetWeather`;
only the server's calls change it. See [docs/LUA.md](LUA.md) for the Addon SDK 2.0 functions.
