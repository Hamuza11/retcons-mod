# Hamada's Mod

[![Get it on PSPStore](https://pspstore.baboonlabs.io/badge.svg)](https://pspstore.baboonlabs.io/app/hamada-s-mod)

Hamada's Mod is a physics sandbox for the Sony PSP, written from scratch in C. It draws directly with the
PSP's GE graphics chip and includes its own physics, ragdolls, audio mixer, NPCs, Lua scripting, and
multiplayer. The current release is **2.2.0** (also shown in the corner of the main menu; the value lives in
`psp/src/version.h`).

The project is a renamed fork of [Retcon's Mod](https://github.com/retcon26/retcons-mod) by Retcon. Its earlier
name was PSP Sandbox.

## Repository layout

| Location | What it contains |
|---|---|
| `psp/` | The PSP engine and game code. |
| `tools/bspconv/` | A Python converter, run on a PC, that turns your own Garry's Mod and Valve game files into PSP data. |
| [retcons-mod-server](https://github.com/retcon26/retcons-mod-server) | Separate repository for a headless Linux dedicated server. |
| [PS2-GMOD](https://github.com/retcon26/PS2-GMOD) | Separate PS2 port. Support ended in 1.8.0; it remains on the 1.3.0 engine. |

## Read this before you start

### No game content ships here

This repository contains code and documentation, not maps, models, textures, sounds, or other game assets.
Those belong to their owners. Build your own data from games you own, and use builds that contain that data
only for yourself. Do not share them.

### The game folder has a new name

On the memory stick, the game lives in `PSP/GAME/HamadasMod`. The first start from that folder imports your
settings, achievements, Workshop choices, server list, and saved builds from `PSP/GAME/RetconsMod` (or
`PSP/GAME/PSPSandbox` for an older install). Remove the old folder after you verify the move.

<p align="center">
  <img src="docs/multiplayer.jpg" width="450" alt="Two PSPs running gm_construct in ad-hoc multiplayer, each showing the other player's character and a first-person physics gun">
  <br>
  <em>Ad-hoc play on two real PSPs in gm_construct: each player sees the other character and holds their own physics gun.</em>
</p>

## Feature summary

| Area | What is included |
|---|---|
| Maps | 250 maps listed in `tools/maps.txt`, the special night map `gm_construct_13`, and maps from your GMod Workshop downloads. |
| Props | About 3,200 total: 191 selected props in 11 lists plus roughly 3,000 extra props from 12 other games. |
| Characters | 48 NPCs and 98 ragdolls, including RED and BLU Team Fortress 2 mercenaries, mingebags, and Counter-Strike: Source and Half-Life: Source characters. |
| Sandbox tools | 14 weapons, 27 Tool Gun tools, drivable Jeep and Airboat, seats, health and suit pickups, ammo, chargers, and saved builds. |
| Modes | Prop Hunt, Zombie Survival, and Deathmatch in Lua; you can add your own Lua modes and addons. |
| Multiplayer | Up to 4 players when hosted on a PSP, or up to 7 on a dedicated server; ad-hoc, Wi-Fi, or online; quick chat and PSP voice chat. |
| Other | 20 achievements, a Workshop switchboard, screenshots, 44.1 kHz sound, and an in-game updater. |

## Device support and data size

The game checks available memory at startup and chooses the matching data set automatically.

| PSP model | Memory available to the game | Files selected |
|---|---|---|
| PSP-2000, PSP-3000, PSP Go, PSP Street | about 52 MB | Full detail: `name.pmap`, `props.ppak`, `npcs.pnpc`, `sounds.psnd` |
| PSP-1000 | about 24 MB | Low detail: `name.low.pmap`, `props.low.ppak`, `npcs.low.pnpc`, `sounds.low.psnd` |

If a full-detail map does not fit in memory when opened, the game loads that map's `.low` copy instead.
Low-detail data reduces map detail, model and texture detail, LOD levels, and animation rates. Sound stays at
44.1 kHz and loads on demand. If your `.low` files were generated with full-detail settings, convert the data
again.

Uncompressed full data is roughly 2.85 GB (2.66 GB as Windows reports it), and maps make up 91% of that.

### Packed formats and free RAM

- **RPKX and RPKZ packing:** When smaller, files are stored as RPKX containers using LZMA; tiny chunks still
  use RPKZ (zlib) when that wins. The engine also reads older raw data. It decompresses into the destination
  buffer with a 16 KB input buffer and no extra dictionary memory. See [docs/STORAGE.md](docs/STORAGE.md).
- **PSN2 sound packs:** Sound packs keep only a small index in RAM. A sound is read from the memory stick the
  first time it plays and kept in a 1 MB cache on a PSP-1000 or a 2 MB cache on a PSP-2000/3000. Unused entries
  are dropped, and the cache empties before a map loads. Reconvert sounds for this format; existing 1.17.0 sound
  packs remain readable.
- **Other memory work in 1.18.0:** Map thumbnails free their memory before loading a map, the HUD canvas grows
  only when needed, texture placement in VRAM is exact, and brush checks use 16-bit stamps.

### Fitting data on a Memory Stick

- `bash tools/bspconv.sh storage` reports the size of your data and the savings from packing.
- `bash tools/bspconv.sh packdata` repacks data made by 1.17.0 or earlier in place, without converting maps
  again. Add `--dry-run` to preview the work.
- `bash tools/bspconv.sh fitdata --out "$PWD/psp/data_128mb" --budget-mb 128` creates a separate playable data
  folder. It takes the UI, support files, one copy of each core pack (using `.low` files when available), the
  GMod maps and `gm_construct_13` first, then other maps as space allows. Add `--with-extras` to include extra
  props. The command lists any maps left out.

Lossless compression cannot make all full-detail data fit in 128 MB; [docs/STORAGE.md](docs/STORAGE.md) has the
details.

To trim data yourself, remove unused maps from `data/maps`. A map consists of `name.pmap` and
`name.low.pmap`; `name.ppak`, `name.low.ppak`, and `name.pnav` appear only when the map has its own props or an
NPC node graph. Keeping only the `.low` versions also works.

## Running the game

Use `psp/make_release.sh` on Ubuntu or `psp/make_release.ps1` on Windows to prepare a copyable folder. The
result, `psp/release/PSP/GAME/HamadasMod/`, contains `EBOOT.PBP`, `CONTROLS.txt`, and `data`.

- **PSP with custom firmware:** copy `psp/release/PSP` to the root of the memory stick.
- **PPSSPP on a PC:** choose File > Load and open `EBOOT.PBP` inside that folder. Keep `data` next to it. Set
  Settings > System > PSP model to **PSP-2000/3000** to use full detail.
- **PPSSPP on iPhone or iPad:** no separate build exists. Copy `psp/release/PSP` through Files > On My iPhone
  > PPSSPP, set the PSP model as above, and launch from the Games tab. iOS does not permit PPSSPP's fast CPU
  mode; reduce Draw distance and Physics quality if performance is poor.

Instructions for creating these files are under [Building from source](#building-from-source).

## Controls

The complete list is in [psp/CONTROLS.txt](psp/CONTROLS.txt).

| Input | Action |
|---|---|
| Analog stick | Walk; swim in deep water |
| Triangle, Cross, Square, Circle | Look |
| R | Fire or use the current primary action |
| L | Jump; fly upward in noclip. While you hold a prop, throw it. |
| D-pad Left (tap) | Select next weapon |
| D-pad Left (hold) | Reload |
| D-pad Right (tap) | Use doors, buttons, and thrusters. With nothing to use in reach, select the previous weapon. |
| D-pad Right (hold) | Turn on the flashlight; hold while pointing at a light prop to carry it |
| D-pad Up | Undo the most recent spawn; hold for voice chat on a PSP |
| D-pad Down (tap) | Toggle crouch; fly downward in noclip |
| D-pad Down (double-tap) | Toggle the scope on a scoped gun without changing crouch; a single tap still toggles crouch |
| D-pad Down (hold) | Open quick chat |
| Select (tap) | Open the spawn menu: L/R change panel, X selects, Triangle marks a favourite, O closes |
| Select (hold) | Toggle noclip |
| Start | Pause menu |

While holding a prop, jumping, crouching, undo, and weapon switching are unavailable. L throws what you hold.
Use the D-pad to turn, push, or pull the prop. When you die, the view moves behind your own body on the ground
until you respawn.

**Pause menu > Controls** shows every button and what it does on one scrollable page. It is there in every
game, including gamemodes. D-pad Up and Down scroll, L and R move one page, and Circle, Start, or X goes back.

The first time the game starts after an update, the main menu shows a short **What's new** note once. It
lists the newest changes to controls and features. Press X, Circle, or Start to close it. The game keeps a
note number in `data/settings.cfg` (`whats_new`) so the note shows only once.

## Weapons

| Weapon | Behavior |
|---|---|
| Hands | R picks up or drops a light prop (up to 35 kg) close to you. L throws it. |
| Physics Gun | Hold R to take hold of any prop or ragdoll limb at any distance. Tap L to throw the prop; hold L to freeze it in place. L freezes a held ragdoll. The D-pad rotates it and moves it closer or farther. Hold X and move the analog stick to rotate it on every axis; you stand still during this. X alone still looks down. |
| Gravity Gun | R pulls in and holds a prop weighing up to 250 kg from as far as 1000 units. R again drops it; L launches it. A heavier prop within 250 units gets punted instead. |
| Tool Gun | R operates the tool selected in the spawn menu's Tools panel. |
| Crowbar, Pistol, .357, SMG, Shotgun, AR2 | R shoots. Reload when empty, or enable Options > Unlimited ammo. The AR2 is automatic and does more damage than the SMG. |
| Crossbow | R fires one fast bolt that drops slightly with distance and deals 100 damage. Bolts stay in walls. It reloads after each shot. It has the strongest scope. |
| RPG | R launches a rocket that follows your aim like HL2's laser-guided rocket. It carries 3 rockets. |
| Grenade | R throws a bouncing grenade with a 2.5-second fuse. You carry 5. |
| Bug Bait | Tap R to throw it and draw antlions to the landing point. Hold R to squeeze it and make antlions follow you. After its first use, antlions stay friendly for the rest of the map and attack the Combine, zombies, and mingebags; headcrabs and antlion guards are unaffected. |

**Scopes:** The .357 Magnum, SMG, Shotgun, AR2, Crossbow, and RPG have a scope. Double-tap D-pad Down (two
quick taps) while the gun is ready to turn the scope on or off. A double tap does not change your crouch or
view height. A single tap still toggles crouch, but with a scoped gun ready it waits a moment first in case a
second tap follows. The round scope zooms in and slows your look for fine aim, and you can walk and look while
it is on. The gun model and the normal crosshair hide while you look through it, and a soft click plays when
the scope opens or closes. L still jumps with these guns out, a quick tap of D-pad Up still undoes, and
holding D-pad Up is still voice chat in multiplayer. The Crossbow zooms in the most. The Pistol has no scope.

Rockets, grenades, and the Explosive tool hurt everyone nearby, including other players. Every weapon uses
GMod's first-person model with the citizen's arms.

You start with all weapons. If you disable **Options > Spawn with weapons**, you get only the Hands, Physics Gun,
Gravity Gun, and Tool Gun. The spawn menu's **Weapons** list can then issue the others one at a time, each with
full ammo. Respawning returns you to the same four. Gamemodes supply their own loadouts regardless of this
option and do not show the Weapons list.

### Tool Gun tools

The Tools panel scrolls through 27 tools in five groups.

**Construction**

- **Balloon** — attaches up to 4 lifting balloons to a prop.
- **Creator** — R spawns the prop assigned to Creator mode. In the spawn menu, press Square on a prop to assign it
  and switch the Tool Gun to Creator mode. PHX Cube is assigned by default.
- **Duplicator** — R on a prop copies it; R on the ground places the copy.
- **No-Collide** — lets a prop pass through other props while still colliding with the world. R again cancels it.
- **Remover** — deletes the aimed prop, NPC, or ragdoll.
- **Weight** — cycles the prop's mass through 1, 10, 50, 250, and 1000 kg.

**Constraints**

- **Ball Socket** — choose a prop, then the object to join; both share a point but rotate freely.
- **Elastic** — choose two points to connect with a stretchy band that pulls them together.
- **Hydraulic** — choose two points; a ram holds them apart. Use extends it to twice its length and then retracts
  it.
- **Rope** — choose two points; they cannot move farther apart than the rope length.
- **Slider** — choose two points; the prop slides along the line between them.
- **Weld** — choose a prop, then another prop or the world, to join them rigidly.
- **Winch** — choose two points for a rope. Use winds it in and then lets it out again.

**Mechanics**

- **Button** — choose the prop it controls, then place the button. Using the button toggles everything joined
  to that prop.
- **Emitter** — produces sparks, smoke, or fire; L changes the type.
- **Explosive** — detonates a prop, throwing nearby props and hurting NPCs and players.
- **Hoverball** — keeps a prop at the height where you placed it.
- **Thruster** — pushes a prop in the direction you fired when placing it.
- **Wheel** — adds a motorized wheel on an axle. The motor drives toward the direction you faced when placing
  it, so place every wheel from behind the cart.

**Poser**

- **Face Poser** — gives the aimed ragdoll an expression: Smile, Grin, Angry, Sad, Surprised, Scared, Pain,
  Shout, or Eyes Shut. L picks the expression; Neutral restores the original face. HL2 and TF2 characters have
  faces; masked models such as the Combine and the Pyro do not.
- **Finger Poser** — poses the aimed hand (or both hands when aiming at the body): Fist, Point, Thumbs Up,
  Peace, Rock On, Open, or OK. L picks the pose; Natural restores it.
- **Inflator** — enlarges the aimed ragdoll part up to 4x.
- **Deflator** — shrinks the aimed ragdoll part down to 0.2x.

**Render**

- **Camera** — R places a camera looking where you look; L cycles your view through each camera and back to
  yourself. Cameras are props, so you can move them with the Physics Gun or weld them to a vehicle.
- **Colour** — paints a prop.
- **Lamp** — casts light in the direction it points, using the colour selected in the Tools panel.
- **Light** — a small light that illuminates its surroundings in the selected colour.

Use (D-pad Right) on a prop toggles its thrusters, hoverballs, wheel motors, winches, hydraulics, lamps,
lights, and emitters. When seated, R toggles all such devices on the contraption. The two closest active lamps
or lights also illuminate the world, in addition to your flashlight.

## Spawn menu

- **Props:** 191 props in 11 panels (Construction, Junk, Furniture, Misc, Vehicles, Shapes, Street, Combine,
  Food, Lab, Items), followed by about 3,000 extra props from 12 games, grouped by game in about 160 lists.
  Square assigns a prop to Creator mode and selects the Tool Gun. Extra props load from the memory stick only
  when spawned. Each player may have up to 40 spawned props, plus the map's own physics props.
- **Items:** Health Kit (+25 health), Health Vial (+10), and Suit Battery (+15 suit power) are collected by
  walking over them when needed. Ammo pickups are Pistol Ammo (+20), .357 Ammo (+6), SMG Ammo (+45), Shotgun
  Shells (+20), AR2 Ammo (+20), Crossbow Bolts (+6), an RPG Round, and a Grenade. They are collected only when
  that weapon is not full, and not while unlimited ammo is on. Health Chargers and Suit Chargers stay where you
  place them (move them onto a wall with the Physics Gun). Tap Use on one to charge until you are full, it
  empties, you walk away, or you tap again. A health charger holds 50 and a suit charger holds 75; both refill
  slowly. Suit batteries and suit chargers require the HEV suit option.
- **NPCs:** 29 entries: classic, fast, poison, Zombine, and Zombie Torso zombies; headcrabs; antlions and an
  antlion guard; Combine soldiers, Elites, Prison Guards, and Metrocops; rebels and medics; citizens; and HL2's
  main characters.
- **Ragdolls:** every NPC plus 50 ragdoll-only characters: additional HL2 people and creatures, CS:S
  counter-terrorists, terrorists, and hostages, Half-Life: Source's scientist, Barney, grunts, and aliens,
  Gordon Freeman, DoD:S soldiers, and Chell.
- **Weapons:** all 14 weapons with GMod icons. X puts one in your hands and fills its ammo if you did not
  already have it.
- **Search:** X on the Search row opens the on-screen keyboard. Type part of a name and confirm. The
  results show matching props, weapons, NPCs, ragdolls, and tools in that order. X on a tool picks it and
  takes out the Tool Gun. X on the Search row opens the keyboard again, with the old text ready to change.
- **Favourites:** Triangle on any tile, or on a tool in the Tools panel, adds or removes it. Favourites show
  in the Favourites list, with a yellow star on tiles and beside tool names. Up to 48 are kept in
  `data/favourites.cfg` on the memory stick.
- **Starter Builds:** Crate Tower, Barrel Bowling, and Domino Run. X places the whole build on the floor in
  front of you. Starter builds use the standard props and fit their real sizes; a missing prop skips the
  build. One Undo removes the whole build. Single player or host only. Starter builds are not favourites.

## NPCs

- **Hostile creatures:** zombies, headcrabs, and antlions chase and attack you. A zombie carries its headcrab,
  which jumps off and continues attacking when the zombie dies.
- **Sawblade cuts:** a thrown Sawblade slices a classic zombie in two as in HL2. The legs fall as a ragdoll,
  while the upper half keeps crawling as a Zombie Torso with its headcrab.
- **Factions:** the Combine attack you, rebels, and monsters. Rebels and medics follow you and fight the
  Combine. Citizens wander and flee. Armed NPCs grip their guns using HL2's bone-merge alignment.
- **Team Fortress 2 mercenaries:** RED and BLU versions fight each other and never attack you. Each class uses
  its own weapon and TF2 sound effects.
  - Scout: scattergun
  - Soldier: rocket launcher (rockets explode on impact and throw props around)
  - Pyro: flamethrower
  - Demoman: grenade launcher
  - Heavy: minigun
  - Engineer: shotgun
  - Medic: syringe gun
  - Sniper: sniper rifle
  - Spy: revolver

  Mercenaries also use TF2 voice lines for spotting enemies, pain, and death. BLU reuses RED's mesh and
  animations, so only extra textures are needed.
- **Mingebags:** parodies of disruptive GMod players. They circle you, bunny-hop, and occasionally swing a
  crowbar that does very little damage. Every few seconds one spawns a bathtub, fridge, or couch beside itself,
  throws a nearby prop at you, or posts chat lines such as "gg ez" or "can i have admin". Only its 16 newest props
  remain, and those do not count toward your prop limit. Zombies and the Combine attack mingebags too.
- **Navigation:** 166 maps contain node graphs from HL2's `info_node` entities, including `gm_construct` and the
  HL2 and Half-Life campaigns. When an NPC cannot walk straight to its goal, A* routing sends it around walls,
  through doorways, and up stairs along those nodes. Blocked routes are retried through other nodes. Citizens
  wander from node to node and flee along the graph. On maps without nodes, NPCs walk directly toward their
  goals.
- **Voices and ragdolls:** NPCs use their own alert, pain, and death sounds. When killed, they become Verlet
  ragdolls that shots and props push around and the Physics Gun can drag or freeze. Use the Face Poser and
  Finger Poser on them.
- **Options:** **NPC thinking** freezes NPCs in place (GMod's `ai_disabled`). **NPCs ignore players** stops them
  from targeting or following you (`ai_ignoreplayers`).

## Vehicles and contraptions

Spawn the HL2 Jeep and Airboat from the Vehicles category and press Use to get in or out. While seated, R
toggles every thruster and hoverball on the contraption. You can also place seats on your own creations.

## Saving and loading builds

**Pause menu > Saves** stores everything players spawned: props with their colour, weight, frozen state, and
no-collide state, plus welds, ropes, ball sockets, elastics, sliders, wheels, winches, hydraulics, thrusters,
hoverballs, balloons, lamps, lights, buttons, and emitters. Files are small text files in `data/saves/` on the
memory stick (or internal storage on a PSP Go).

| Input | Save menu action |
|---|---|
| X | Save the current build, then enter a name on the on-screen keyboard |
| X on an existing save | Load it on any map at the floor point you face, facing your direction |
| Square on an existing save | Load it at its exact original position on its original map |
| Triangle on an existing save | Delete it; press twice to confirm |

One Undo removes a whole loaded build. Props are matched by name, so full-detail saves also load with PSP-1000
packs; anything absent from the installed packs is skipped. In multiplayer, the host saves and loads builds
because the host owns the world state. On a client, Pause menu > Saves lists the saves on that PSP, and X sends
the selected save to the host as a blueprint.

The **Blueprint tool** (Tool Gun > Construction) builds on the same library. Aim at a spawned prop and press R
to copy it and every prop linked to it by active joints, then aim where it should go and press R again. A wire
box previews each prop. While the preview is active, D-pad Left and Right turn it in 15-degree steps, D-pad Up
and Down lift it, L cycles grid snap, Square saves the copy as `Blueprint 1`, `Blueprint 2`, and so on, and
Circle cancels. Placement snaps to **Options > Grid snap** (Off, 8, 16, 32, or 64 units; default 16), and the
Duplicator tool snaps too. Saved blueprints show in Pause menu > Saves and load normally.

**Build Together:** multiplayer clients can use the Blueprint tool too. A client's capture is made by the host
from the real world state and sent back as the normal Build text in 1 KB chunks. The client previews and saves
it locally, then asks the host to place it. A client can also pick a build saved only on its own PSP in Pause
menu > Saves and press X. The client uploads that Build text to the host, then previews it and asks the host
to place it. The host keeps one cached copy per client, places with the client as the prop owner, and sends
the result. One Undo removes that client's placement.

**Shared blueprints, permissions and downloads** finish Build Together. Every finished capture (by the host or
a client) or completed upload joins the host's shared library (8 entries). A client opens Pause menu > Build Together to pick one and place it back
in the world. The host sets who may use blueprints in Pause menu > Build Together: **Everyone**, **Chosen
players** (a per-player allow list) or **Nobody**. The host also limits one placement to 100 props, with a 0.5 s
placement cooldown and a 2 s upload cooldown. On a client, Pause menu > Saves has a top row, **+ Download host
build**, that saves the host's whole world build locally as `Host Build 1`, `Host Build 2`, and so on. See
[docs/BLUEPRINTS.md](docs/BLUEPRINTS.md) for the packet layout and sharing rules. Network protocol is 18:
2.0.0 to 2.2.0 builds play with each other and need a dedicated server with protocol 18.

**Living worlds** add optional time of day and weather. In single player or as host, Pause menu > World picks
Day, Sunset, Night or Auto time (one full day in 8 minutes) and Clear, Rain, Storm or Snow weather. Time changes
the sky, fog and screen tint; weather adds rain streaks, snow flakes and storm flashes. The host's state goes to
every client. Gameplay rules do not change. Lua addons use the Addon SDK 2.0 functions in
[docs/LUA.md](docs/LUA.md). The new particles also show fire and smoke after explosions, sparks and smoke where
bullets hit, and muzzle smoke from your own gun.

## Screenshots

**Pause menu > Screenshot** writes a PNG that includes the HUD but excludes the pause menu. It goes to
`PSP/PHOTO/HamadasMod/` on the memory stick or PSP Go internal storage, where the XMB Photo app can display
it. On a PC these are normal PNG files named after the map, such as `gm_construct_0001.png`,
`gm_construct_0002.png`, and so on. In PPSSPP, look under `PSP/PHOTO` in its `memstick` folder
(`Documents/PPSSPP` on Windows).

## Gamemodes

On the New Game screen, **Triangle** chooses the gamemode shown at top right; this works for solo play and
hosting. Joining a game uses the host's mode. Online Servers shows each server's mode beside its map.

Gamemode games disable building. Hold Select for the scoreboard, use only the loadout supplied by the mode, and
press L or R after death to change which player you watch.

- **Prop Hunt:** props disguise themselves as map objects. Hunters start blindfolded for 30 seconds, then get
  three minutes to find the props. Shooting a real prop costs the hunter 5 health. As a prop, Use on a map prop
  changes your disguise, switches you to a behind-the-back view, and gives larger props more health. Quick chat
  provides taunts. Teams exchange roles each round. Two or more players are needed for a real game; alone, you
  can still test disguises.
- **Zombie Survival:** successive waves grow larger, adding fast zombies from wave 3, poison zombies from wave
  5, and zombines from wave 7. Each wave also brings more weapons. Clearing a wave revives dead players and
  scatters ammo and supplies. Use picks up light props to barricade doors. Play alone or in co-op; maps with a
  node graph work best (`gm_construct`, `gm_flatgrass`, and the HL2 campaign).
- **Deathmatch:** free-for-all. The first player to 15 kills wins, or the leader wins after ten minutes. When
  played alone, Combine soldiers join as opponents.
- **King of the Hill:** free-for-all. Each round picks one hill, marked by a frozen yellow prop; be the only
  player inside it to score 1 point a second. A contested hill scores nothing. First to 90 points wins, or the
  highest score after 8 minutes. Rounds restart after 8 seconds. Alone, Combine soldiers join as targets and do
  not score or contest the hill.

Dedicated servers enable a mode with `gamemode prophunt` in `server.cfg`, or `gamemode NAME` in the console.

## Lua addons and custom gamemodes

- `data/lua/autorun/` — every `.lua` file here runs when a map loads.
- `data/lua/maps/<map>.lua` — runs only on the named map.
- `data/lua/gamemodes/<name>.lua` — defines a custom gamemode that appears under New Game's Triangle.

The API follows GMod's style and includes `hook.Add`, `timer`, `player.GetAll`, `ply:Give`, `ply:SetTeam`,
`ply:Spawn`, `ply:Freeze`, `ents.Create`, `npc.Spawn`, `team.SetUp`, networked variables, `PrintMessage`,
`draw.RoundedBox`, and more. It adds helpers such as `ply:Disguise` for Prop Hunt. Read
[docs/LUA.md](docs/LUA.md) for the full reference and a gamemode guide. The built-in modes live in
[psp/lua/gamemodes](psp/lua/gamemodes). A small example is
[psp/data/lua/autorun/example.lua](psp/data/lua/autorun/example.lua), where using a prop launches it.

## Multiplayer

A PSP-hosted game supports up to 4 players; a dedicated server supports up to 7. The host simulates physics,
NPCs, ragdolls, and doors. There are three ways to connect:

- **Host Game / Join Game:** direct ad-hoc connection between PSPs; no access point required.
- **Host on Wi-Fi:** host through an access point using the first connection configured in System Settings >
  Network Settings. Other PSPs on that Wi-Fi see the game in Online Servers.
- **Online Servers:** lists games on your Wi-Fi, public dedicated servers from a server list, and entries you
  add. Triangle adds a server by name or `1.2.3.4`, with optional `:port` when it is not the default 18256.
  Square removes an entry, and X joins. R sets the server list address so every public server it knows appears
  without manual entry. Entries are stored in `data/servers.cfg`.

A **dedicated server** ([retcons-mod-server](https://github.com/retcon26/retcons-mod-server)) runs the game
engine unattended on a Linux PC or rented server for up to 7 PSPs. It supports a password (shown as "locked" in
Online Servers, which then asks for it), a map rotation that moves every PSP to the next map automatically, and
autosaves of the players' build every few minutes that reload when the map returns. Its console can kick
players, show chat, change maps, and load saved builds. To accept players outside your network, forward UDP
port 18256 to the server PC.

A **server list** is the same program in list mode: `retcons-mod-server --mode list`, UDP port 18257. Dedicated
servers set `list` to its address and report every 30 seconds. A PSP requests servers matching its game version
from the list, then queries each server directly, so only answering servers are displayed.

Doors, buttons, and triggers respond to all players, not only the host; TF2 spawn doors therefore open for
everyone.

### Profile and networking behavior

**Multiplayer > Profile** holds how other players see you:

- **Name:** X opens the keyboard. An empty name uses the PSP nickname.
- **Player model.**
- **Player colour:** tints your model and name tag.
- **Physics gun colour:** sets your beam colour.

Name tags appear above characters, and physics gun beams use their owner's colour. All players need the same
game version, shown in the main menu corner. Guns and the crowbar damage other players unless God mode is on.
The host simulates ragdolls and sends their poses so everyone sees the same motion. The host drives vehicles
for any player riding inside.

**Quick chat:** hold D-pad Down to open a wheel of messages and gestures. Point the analog stick toward an
entry, use L or R to change pages, and release Down to send it. Messages are Hello!, Thanks!, Yes, No, Follow
me!, Wait here, Help!, and Look at this!; they appear in chat with your name. Gestures are Wave, Salute, Yes,
No, Come here, Cheer, Laugh, and Dance. They use GMod's animations, are visible to everyone, and show on your
own character in third-person view. Walking cancels a gesture. HL2 people and the Combine can perform them;
TF2 mercenaries cannot because their rigs differ. Rebuild the NPC pack with `bash tools/bspconv.sh npcs` to
get gesture support.

**Voice chat on a PSP:** hold D-pad Up to transmit; a quick tap still performs Undo. Use the PSP-3000's
built-in microphone or a headset microphone on a PSP-2000. The microphone is active only while Up is held.
Audio is sent as 4-bit ADPCM at 11 kHz (about 5.5 KB/s) and relayed by the host.

Ad-hoc wireless works between PSPs, or between PPSSPP instances configured for ad-hoc networking. Wi-Fi play
uses an access point; enable networking in PPSSPP for it.

## Workshop

Main menu > Workshop switches content on and off, like GMod's addon list. It has three tabs. L and R change
tabs, X toggles the highlighted entry, and Triangle toggles the whole tab (or the whole game on the Maps tab).

- **Maps:** grouped by game (Sandbox, Counter-Strike, Half-Life 2, HL2 Deathmatch, HL Deathmatch, Half-Life,
  Day of Defeat, Team Fortress 2, and Workshop for your GMod Workshop maps). Each game shows how many maps are
  enabled. X opens a game's map list. Disabled maps disappear from Start New Game and Host Game.
- **Addons:** Lua gamemodes (labelled Gamemode) and Lua addons from `data/lua/autorun`. A disabled mode is
  removed from New Game's Triangle list, though you can still join a game running it. Disabled addons do not
  run.
- **Custom:** Workshop characters (`game=workshop` entries in `tools/npcs.txt`). Disabled characters are
  removed from the spawn menu's Workshop list and from selectable player models.

Disabled entries are stored in `data/workshop.cfg`.

## Achievements

Main menu > Achievements lists 20 achievements, with progress bars on counted ones. They are saved in
`data/achievements.cfg`, and an in-game notification appears when one unlocks.

| Achievement | Requirement |
|---|---|
| Getting Started / Regular / Addict | Play for 10 minutes / 1 hour / 10 hours (in-game time only; menus do not count) |
| Not Alone | Finish a game with at least one other real player, hosting or joining |
| Full House | Play with all four players |
| The Real Deal | Play on a real PSP rather than an emulator |
| Old Faithful / Slim and Bright / On the Go | Play on a PSP-1000 / PSP-2000 or 3000 / PSP Go |
| Creator | Spawn 100 props |
| Mingebag Hunter | Kill 10 mingebags |
| Explorer | Play on 10 different maps |
| Save Point | Save a build |
| Deja Vu | Load a saved build on a map other than the one where it was built |
| Online | Join a dedicated server |
| On the Air | Host over Wi-Fi and have someone join |
| Yes, I'm the real Hamuza11 | Play on a dedicated server with the name Hamuza11 |
| Hide in Plain Sight | Win a Prop Hunt round as a prop without being found |
| Survivor | Reach the end of wave 10 in Zombie Survival |
| Top Frag | Win Deathmatch against at least one other player |

The PSP cannot report its model to software, so the achievements page's "Playing on" line uses clues:

- **PPSSPP:** its settings files exist on the memory stick. The game checks only that they exist and never
  reads their contents.
- **PSP-1000:** 32 MB of RAM.
- **PSP Go:** internal storage exists.
- **PSP-2000 or 3000:** everything else; these two cannot be distinguished.

## Options

The Options menu contains sound, look speed, invert look, God mode (also applies when you host), player model,
third-person view, NPC thinking, NPCs ignore players, unlimited ammo, HEV suit (starts at 100 suit power and
absorbs 80% of damage as in HL2), spawn with weapons (when off, start with the four toolbox items and use the
spawn menu's Weapons list for the rest), show HUD, crosshair, show FPS, target FPS, draw distance, LOD distance,
texture filtering, physics quality, debug overlay, updates, and credits.

- **Target FPS** locks the pace to 25, 30, 60 (default), or 120 frames per second. Modes 25 and 30 are steadier
  than a rate that keeps falling, and physics still runs in real time. The screen refreshes at most 60 times a
  second, so 120 removes that wait: input reacts sooner, but the image may tear.
- **Texture filtering** is Off by default, using nearest texels and mip levels for a crisp look. On enables
  smooth filtering.
- **LOD distance** controls how far props, map props, and NPCs remain visible before they pop out: 0.5x, 0.75x,
  1x (default), 1.5x, or 2x the normal distance (2,400 units for props, 2,200 for NPCs, plus each map prop's
  fade distance). Draw distance still sets the absolute limit. Larger values cost frame rate in busy maps;
  smaller values help performance.

### In-game updates

**Options > Updates** checks GitHub over Wi-Fi from the main menu (not during a game) and installs newer
releases. It uses the first connection from the PSP's Network Settings, so configure one and turn on the WLAN
switch first. If a release is available, the page shows its notes; X downloads it (about 1.2 MB), verifies
GitHub's checksum, and replaces `EBOOT.PBP`. Restart the game to apply it.

- Only the game program updates. Maps, props, NPCs, and sounds come from your own PC conversion, so a release
  that requires new data refuses to install and asks you to rebuild data and game on your PC.
- The previous version remains as `EBOOT.OLD` in the game folder. To revert, delete `EBOOT.PBP` and rename
  `EBOOT.OLD` to `EBOOT.PBP`.
- Downloads are verified against GitHub's certificate. A wrong PSP date is not a problem (1.9.0 required a
  correct date; set the date and time before updating on that version).
- Each attempt is recorded in `data/update.log` for troubleshooting.

## Maps

`tools/maps.txt` defines 250 maps from your game installs. Paths are relative to `steamapps/common`, so the list
works with any Steam library location.

| Source game | Maps |
|---|---|
| Garry's Mod | `gm_construct`, `gm_flatgrass` |
| Half-Life 2 | Full campaign (`d1_`, `d2_`, `d3_`) |
| Half-Life | Full original campaign converted from GoldSrc (`hl1_`) |
| HL2 Deathmatch | `dm_` maps |
| Half-Life Deathmatch: Source | `crossfire`, `bounce`, `datacore`, `frenzy`, `stalkyard`, `undertow`, and others |
| Counter-Strike: Source | `cs_` and `de_` maps |
| Day of Defeat: Source | `dod_` maps |
| Team Fortress 2 | 22 official maps covering all modes, including 2Fort, Turbine, Dustbowl, Granary, Badwater, Gold Rush, Viaduct, Hydro, Hightower, Doomsday, and Mannworks |

The build skips maps from games you do not own and notes each one. Owning only Garry's Mod gives you
`gm_construct`, `gm_flatgrass`, and your converted Workshop maps.

### Workshop maps

Run `bash tools/bspconv.sh workshop` to convert maps from your GMod Workshop downloads. Steam stores these in
`steamapps/workshop/content/4000` inside GMod's library. Each addon containing maps is unpacked once into
`tools/workshop_cache`. Its maps look for textures and models where GMod would: the map itself, the addon,
other Workshop addons (content packs), GMod's game files, then Counter-Strike: Source, the HL2 episodes, Team
Fortress 2, and Half-Life: Source if installed.

Converted maps appear under **Workshop** in Start New Game and in Main menu > Workshop, with thumbnails when
the addon includes them. `data/maps/workshop.txt` records them. Use `--list` to display detected maps, `--all`
to force all maps to convert again, and `--jobs N` to convert maps in parallel. Large maps need substantial
memory, so conversion stays single-threaded unless you ask for more jobs.

A Workshop map whose name already appears in `maps.txt` is skipped. Very large maps may fit on a PSP only in
`.low` form (`gm_bigcity`'s `.low` file was 10.3 MB before low-detail packing and visibility improvements;
reconvert maps made by older converters). If even the `.low` file exceeds about 14.5 MB, the converter and
`--list` report "too big for a PSP", and the game shows an error if you try to load it. Maps keep at most 224
physics props; Prop Hunt maps often contain hundreds, so only the first 224 load. Every player needs the same
Workshop map converted before playing together.

### gm_construct_13

This variant of `gm_construct` takes place at night in heavy, dark fog. A black figure occasionally appears at
the edge of your vision; looking directly at it or walking toward it makes it vanish. It reuses
`gm_construct`'s files and needs no extra space.

## Building from source

You must build the game yourself because the data comes from Valve games you own and cannot be shared. The
build has two parts: a **data** conversion on your PC and an **EBOOT** compiled with the PSP SDK. Everything
runs on normal Ubuntu; WSL is not needed.

### One-time setup

Install the required Linux packages:

```bash
sudo apt-get update
sudo apt-get install -y build-essential cmake pkgconf libusb-0.1-4 fakeroot python3 python3-numpy python3-pil mpg123 fonts-dejavu-core git
```

`mpg123` decodes TF2's MP3 voice lines, and `fonts-dejavu-core` supplies menu and icon fonts for the
converter.

Install the [pspdev](https://github.com/pspdev/pspdev) PSP SDK into `~/pspdev`:

```bash
cd ~
wget https://github.com/pspdev/pspdev/releases/latest/download/pspdev-ubuntu-latest-x86_64.tar.gz
tar -xzf pspdev-ubuntu-latest-x86_64.tar.gz
```

`psp/build.sh` locates this folder without help, so no `PATH` change is needed.

Install your games through Steam. Garry's Mod is required. Half-Life 2, Half-Life (and Half-Life: Source),
Team Fortress 2, Counter-Strike: Source, and Day of Defeat: Source add extra maps, props, and characters when
present. Garry's Mod alone is enough to build; missing games are skipped.

The converter searches Steam libraries automatically, including `~/.local/share/Steam`, `~/.steam/steam`,
Flatpak and Snap locations, and libraries listed in `steamapps/libraryfolders.vdf`. Map paths are relative to
`steamapps/common`, so they work in any library. For a library Steam does not list, set
`STEAM_LIBRARY=/path/to/library` or `STEAM_LIBRARIES` (colon-separated). If Garry's Mod is in an unusual
place, pass `--gmod /path/to/GarrysMod` or set `GMOD_DIR=/path/to/GarrysMod`; for example:

```bash
GMOD_DIR="$HOME/Games/GarrysMod" bash tools/rebuild_all.sh
```

Clone the repository:

```bash
git clone https://github.com/Hamuza11/retcons-mod.git
cd retcons-mod
```

### Full build

Close PPSSPP first, because it locks `EBOOT.PBP` while running. From the `retcons-mod` folder:

```bash
bash tools/rebuild_all.sh
```

This converts every installed map from [tools/maps.txt](tools/maps.txt) (about 250 with all games installed,
which can take a few hours), converts maps from your GMod Workshop downloads, builds the packs in `psp/data/`
(props, NPCs, first-person weapons, sounds, fonts, and icons), and compiles `psp/EBOOT.PBP`. Extra props from
other games are a separate, slower step:

```bash
bash tools/bspconv.sh extras
```

### Creating a copy for a PSP or PPSSPP

Prepare the release folder:

```bash
bash psp/make_release.sh
```

This produces `psp/release/PSP/GAME/HamadasMod/`. Copy `psp/release/PSP` onto the root of the memory stick (or
into PPSSPP's `memstick` folder), merging it with the existing `PSP` folder. Add `--dev` to build
`psp/release_dev/`, a smaller copy under 500 MB containing only the maps in
[psp/dev_maps.txt](psp/dev_maps.txt), for faster copying and testing.

To update an existing PSP copy, run `bash psp/make_release.sh --update`. This creates `psp/update/` containing
the game and only files changed since your last release or update folder; on the first run, provide a start
date such as `--update --since 2026-10-16`. Copy `psp/update/PSP` over the memory stick's `PSP` folder the same
way. For an older install still in `PSP/GAME/RetconsMod` or `PSP/GAME/PSPSandbox`, add `--folder RetconsMod` or
`--folder PSPSandbox` to target it.

On Windows, `psp/make_release.ps1` provides the same options as `-Dev`, `-Update`, `-Since`, `-Folder`, and
`-MaxMB`.

### Rebuilding one part

After a full build, you can redo individual steps from the `retcons-mod` folder in Ubuntu:

| Goal | Command | Input |
|---|---|---|
| Compile game code only | `bash psp/build.sh` | `psp/src/` |
| Rebuild the PSP copy folder | `bash psp/make_release.sh [--dev] [--update] [--since DATE]` | `psp/EBOOT.PBP`, `psp/data/` |
| Publish a GitHub release | `bash psp/publish_release.sh [--repo OWNER/REPO]` | `psp/EBOOT.PBP`, `docs/CHANGELOG.md` |
| Convert one map | `tools/bspconv.sh convert <path to map.bsp>` | a `.bsp` file (full path or relative to `steamapps/common`) |
| Convert all installed listed maps | `tools/bspconv.sh convert --maps [LIST]` | `tools/maps.txt` |
| List installed listed maps | `tools/bspconv.sh maps [--installed]` | Steam libraries |
| Convert maps added to the list | `tools/convert_new.sh [jobs] [all]` | `tools/maps.txt` |
| Convert GMod Workshop maps | `tools/bspconv.sh workshop [--list] [--all]` | Steam's Workshop folder |
| Rebuild NPC navigation | `tools/bspconv.sh nav` | each map's `info_node` entities |
| Build props and weapon models | `tools/bspconv.sh props` | `tools/props.txt` |
| Build extra props from other games | `tools/bspconv.sh extras` | installed games |
| Build NPCs and ragdolls | `tools/bspconv.sh npcs` | `tools/npcs.txt` |
| Build animated first-person weapons | `tools/bspconv.sh vmodels` | the `vm` models in `tools/props.txt` |
| Build sounds | `tools/bspconv.sh sounds` | `tools/sounds.txt` |
| Preview first-person poses | `tools/bspconv.sh preview <model.mdl> [--arms ARMS.mdl] [-o sheet.png]` | converted weapon and arm meshes |
| Build fonts, spawn icons, map thumbnails | `tools/bspconv.sh ui` | the lists above |
| Compress or upgrade data in place | `tools/bspconv.sh packdata [--dry-run]` | an existing data folder from 1.17.0 or earlier |
| Create a playable folder under 128 MB | `tools/bspconv.sh fitdata --out "$PWD/psp/data_128mb" [--budget-mb 128] [--with-extras]` | an existing data folder |
| Report data size and compression savings | `tools/bspconv.sh storage [--data PATH]` | all data files |

Run `bash psp/make_release.sh` again afterwards, or `bash psp/make_release.sh --update` to collect only the
changed files.

### Output files

Since 1.18.0, converter output is packed by default. Whole files become RPKX containers (LZMA) when that saves
space, while small chunks stay RPKZ (zlib) when it is smaller. Extra-prop models are packed individually behind
`props_x.idx`; icons use `PXI2`, and thumbnails use `PTH2`. The engine reads RPKX, RPKZ, and raw files. See
[docs/STORAGE.md](docs/STORAGE.md).

- **Maps:** `psp/data/maps/<map>.pmap` (full detail) and `<map>.low.pmap` (low detail), the map's own props
  in `<map>.ppak` and `<map>.low.ppak`, and its NPC node graph in `<map>.pnav` when `info_node` entities exist.
  Without a node graph, NPCs move directly toward their goals.
- **NPCs:** `npcs.pnpc` and `npcs.low.pnpc`, containing faces baked from the Face Poser's flex rules and hands
  with fingers for the Finger Poser. The converter also writes `npcs.ps2.pnpc` for the unsupported PS2 port;
  the PSP ignores it.
- **Weapons:** GMod's `c_` models with the player's arms bone-merged go into `vmodels.pvmd` and
  `vmodels.low.pvmd`, with draw, idle, fire, and reload animations. Without these files, the game displays the
  static prop-pack models.

### Presets, manifests and the build cache

`convert`, `props`, `npcs`, `sounds`, `vmodels` and `workshop` accept
`--preset ultra-low|low|balanced|high` (`preview` accepts it too). `ultra-low` writes `.low` files, `low`
keeps the old low-detail budgets, `balanced` writes full-detail files with middle budgets, and `high`
keeps the old full-detail settings. Without `--preset`, the old `--tier high|low|both` choices work as
before; with no flags, both files are built (`workshop` converts both detail levels the same way). `npcs`
also keeps `npcs.ps2.pnpc` and the old `--tier` choices.

Map, prop, NPC, view-model, sound, extra-prop, UI and Workshop builds print a summary with original
size, converted size, savings and skipped assets. Each build writes a JSON manifest as
`<output>.manifest.json` (for example `props.ppak.manifest.json`) with the source path, content hash,
preset, LOD, triangle count, warnings and skipped entries. `convert`, `props`, `npcs`, `sounds` and
`vmodels` also keep `.bspconv-cache.json` in the output folder: an unchanged build is skipped only when
its input fingerprint and recorded output files (including the manifest) still match. The fingerprint
includes the converter's own code, so a converter update rebuilds old outputs, and recorded output paths
are absolute so a build skips from any folder. `extras`, `ui` and `workshop` rebuild every time; Workshop
logs include each map's manifest summary. Outputs and manifests are replaced atomically, and `PmapWriter`
checks PMAP sections before compression.

Map conversion validates BSP lump ranges, face/edge/texinfo/dispinfo/lightmap/leaf/entity indices and
visibility rows. It checks each PVS row against the source cluster visibility before writing. The
converter version is 2.0.0; PMAP v7, RPKX/RPKZ and all old pack formats stay compatible.

`tools/bspconv.sh preview <model.mdl> --arms <arms.mdl> -o sheet.png` renders idle, draw, fire and
reload poses into one contact sheet with the same meshes and merged skeleton as `vmodels`. Missing
actions become labelled placeholder tiles. Options include `--preset ultra-low|low|balanced|high`
(or the same names with `--tier`), `--skin N`, `--size PX` and `--no-arms`.

These checks pass on synthetic fixtures. Real game assets and a PSP/PPSSPP run were not available for
this rewrite, so real-asset output, map sizes/RAM and on-device rendering are unverified.

Run all converter tests from the `retcons-mod` folder with:

```bash
python3 tools/tests/run_all.py
```

`tools/tests/make_smoke_data.py` still writes a small synthetic data folder without Valve files for a
PPSSPP smoke test; see [docs/STORAGE.md](docs/STORAGE.md).

### Publishing a release

Options > Updates installs versions published as GitHub releases containing `EBOOT.PBP`. Bump `GAME_VERSION`
in `psp/src/version.h`, add the release section to `docs/CHANGELOG.md`, build, commit, and push. Then, with the
[GitHub CLI](https://cli.github.com) installed and signed in, run:

```bash
bash psp/publish_release.sh
```

On Windows, use `powershell -File psp/publish_release.ps1`. Both publish to `Hamuza11/retcons-mod` by default
and verify that your commit is on that repository's branch. Pass `--repo OWNER/REPO` (`-Repo` in PowerShell) to
change the target.

The script creates release `vX.Y.Z` using the matching changelog section as notes. Only `EBOOT.PBP` is
published; game data is never uploaded. If a change makes older converted data unusable, also increase
`GAME_DATA_VERSION` in `version.h`; PSPs with older data then receive a message to rebuild it on a PC.

## How the converter processes game files

- **Map geometry:** brush faces and displacements become indexed triangles. Faces are split on a world-aligned
  grid only where the lightmap has detail. Each vertex takes 16 bytes with 16-bit UVs and positions.
- **GoldSrc maps (Half-Life):** brushes are rebuilt from the collision hull's BSP tree, lighting is converted
  to Source format, and textures come from WAD files.
- **Lighting:** baked lightmaps become vertex colours rendered with the GE's 2x colour doubling. Props receive
  per-area ambient light plus the sun, with a shadow test toward the sun.
- **Textures:** VTF base textures are resized to at most 128 px, converted to 256-colour paletted T8, swizzled,
  and given mip levels. The most frequently used textures are copied at load time into the roughly 1.2 MB of
  free VRAM.
- **Visibility:** per-cell and per-material triangle batches (1024 units at full detail, 2048 at low detail) and
  static props each store a bitset of clusters that can see them. Rows are run-length coded, and identical
  rows are stored once; the game decodes a row when you enter a new cluster. Quantized duplicate vertices and
  triangles that collapse are removed from every map. PMAP v7 stores PVS bits in spatial order (`PVSM`) for
  better row compression; `gm_bigcity`'s table fell from 7.8 MB to 2.7 MB even before `PVSM`.
- **Collision:** brush planes with bevels, displacement triangles as prism brushes, static brush entities, and
  convex pieces of solid static props (so a door frame leaves its opening clear). A displacement prism uses its
  bounding box instead of six axis bevel planes, which the game generates during traces; terrain maps
  previously produced hundreds of thousands of unique planes this way.
- **Entities:** sliding and swinging doors, buttons, fans, and triggers are linked through Source I/O outputs
  such as "button OnPressed -> door Open". Static props and map physics props come with their models.
- **Props:** MDL/VVD/VTX models are converted at a LOD that fits the triangle budget, simplifying when no low
  LOD exists. Real masses, surface types, and convex collision hulls come from `.phy`. The `.low` packs use LOD
  2, lower triangle budgets, and smaller textures for the PSP-1000; `extras` builds separate low and full
  models.
- **Weapons:** GMod's `c_` models are bone-merged with `c_arms_citizen`, posed in the idle animation, and baked
  into a single mesh. The physics gun is the gravity gun model recoloured blue.
- **NPCs:** rigid-skinned models bake idle, walk, run, attack, and death animations into per-bone matrices.
  Headcrab and waist bones are tagged for zombies, and guns align to the hand bone as in Source. Face Poser
  expressions are baked by evaluating the model's flex rules and summing vertex offsets. Because Valve's low
  LODs merge fingers into the hand, finger bones come from the coarsest LOD that still has them and are thinned
  to about 100 triangles per hand.
- **NPC navigation:** `info_node` entities are lowered to the floor and linked when a character-sized box can
  travel between them with floor underneath, tested against the converted map's collision. The game plans
  paths over the graph with A*.
- **Sound:** WAV files (PCM and MS-ADPCM) become mono 44.1 kHz audio, mixed through 16 voices with 3D panning.

## Physics and collision

- **Rigid props:** boxes, spheres, cylinders, and convex hulls are simulated using surface sample points.
  Contacts use sequential impulses with friction. Supported behaviors include welds, ball sockets, ropes,
  elastics, sliders, thrusters, hoverballs, water buoyancy, sleeping, and freezing.
- **Swept movement:** fast props sweep along their path and stop at thin walls rather than passing through.
- **Character collision:** players and NPCs collide with props' actual rotated shapes. You can walk out of a
  prop pushed into you.
- **World traces:** traces follow the BSP tree along the full path, so long traces do not miss walls.
- **Ragdolls:** Verlet ragdolls with braced joints collide with the world and props.
- **Blood and bullet holes:** flesh hits spray blood drops and leave HL2 blood splats; bullets leave wall and
  prop holes based on the prop's material. Holes on props move with them. They use HL2-style modulate decals
  (surface colour times texture), receive the surface lighting, and are offset from the surface by an amount
  that grows with distance to avoid flicker in the PSP's 16-bit depth buffer. Splats that would cross an edge
  are shrunk. Pause > Clean Up Props removes them.
- **Vehicles:** each is one rigid body. The Jeep uses four raycast wheels with springs, grip, steering, and
  all-wheel drive. The Airboat uses four floats that also support it on water, plus a thrusting fan and
  steering rudders.
- **Doors:** brush doors slide or swing, driven by Source I/O from buttons and triggers, including triggers'
  OnEndTouch outputs (so TF2 spawn doors close behind players) and wildcard targets. Models parented to a door
  move with it, including TF2's sliding panels and handles. HL2 model doors (`prop_door_rotating`) open away
  from you with Use, and double doors open together. Locked doors stay closed.

## Version history

The three newest releases are below. [docs/CHANGELOG.md](docs/CHANGELOG.md) contains every version, its date,
its changes, and multiplayer compatibility.

| Version | Highlights |
|---|---|
| 2.2.0 | Spawn menu search, favourites and Starter Builds, L throws a held prop, double-tap D-pad Down scope toggle with crouch untouched, missing fire-sound fallback, Pause menu > Controls, and the one-time What's new note (protocol 18) |
| 2.1.1 | Scopes on all larger guns with a round scope view, look down while grabbing, Physics Gun launch, third-person death view, and previous weapon on a D-pad Right tap (protocol 18) |
| 2.1.0 | Crossbow scope, look down while grabbing, Physics Gun launch, third-person death view, and previous weapon on a D-pad Right tap (dev release; use 2.1.1) |
| 2.0.0 | Blueprint tool and library, grid snap, ghost preview, Build Together (client capture, upload, placement, shared library, permissions, host build download), living worlds and particles, Addon SDK 2.0, King of the Hill |

## Roadmap

**Completed**

- PSP renderer, camera, memory tier detection, and full/low data tiers.
- BSP, VPK, VMT, and VTF readers; GoldSrc (Half-Life) maps; map geometry, lighting, textures, visibility, and
  collision conversion.
- Source-style movement with jumping, crouching, stairs, slopes, swimming, and noclip.
- Props with physics, constraints, and water; Physics Gun, Gravity Gun, and Tool Gun; spawn menu and undo.
- Doors, buttons, fans, triggers, and I/O outputs; static props and map physics props; skybox textures and
  light styles.
- Lua scripting layer and API, plus Prop Hunt, Zombie Survival, and Deathmatch.
- Animated first-person weapon models, PvP damage, blood, flashlight, HEV suit, health and ammo items, chargers,
  and the full weapon lineup.
- NPCs with baked skeletal animation, voices, weapons, ragdolls, headcrabs, sawblade cuts, node navigation, and
  Face Poser and Finger Poser support.
- Drivable Jeep and Airboat, seats for contraptions, camera tool, Inflator and Deflator, bullet holes and
  decals.
- Team Fortress 2 maps, props, and characters; RED and BLU mercenaries with class weapons and voice lines;
  thousands of extra props from other games.
- Ad-hoc and Wi-Fi multiplayer, Linux dedicated servers, server list, profiles and name tags, synced ragdolls,
  doors for every player, quick chat, voice chat, and up to 7 players on a dedicated server.
- Saves, screenshots, achievements, options such as unlimited ammo, HEV suit, and spawn with weapons, Target
  FPS, LOD distance, Grid snap, and updates over Wi-Fi.
- Precision Building: Blueprint tool with linked-prop capture, ghost preview, rotate and lift controls, auto-named
  blueprint library saves, and grid snapping for blueprints and the Duplicator.
- Build Together: clients capture and place blueprints through the host. The host caches one Build text copy per
  client and serves it in 1 KB chunks with a pull-and-retry transfer. Clients can also upload a build saved only
  on their own PSP; the host checks the chunks, caches the Build text, and places it as that player with their
  ownership and Undo. The host keeps a shared library of 8 blueprints, controls access (Everyone, Chosen
  players, Nobody) and limits placement to 100 props with short cooldowns. Clients can download the host's whole
  build to a local save. See [docs/BLUEPRINTS.md](docs/BLUEPRINTS.md).
- Living worlds: host-chosen time of day and weather (clear, rain, storm, snow) with sky, fog, tint, rain, snow
  and lightning effects, synced to clients; fire, smoke and spark particles for explosions, impacts and muzzle
  flashes. Addon SDK 2.0 adds world, weather, effect, notification and blueprint-access functions plus the
  `BlueprintPlaced` hook. New Lua mode: King of the Hill.
- Workshop maps and addon toggles, custom characters, storage report, RPKZ and RPKX compression, `packdata`,
  `fitdata`, and PS2 support through 1.8.0 (now frozen at engine 1.3.0).

**Planned**

- Dedicated server parity for 2.0 (protocol 18, shared blueprints, access controls, living worlds and SDK 2.0).
- More player customization: model skins and bodygroups, in addition to player models and player and Physics
  Gun colours.
- Native Windows build of `retcons-mod-server` (it runs on Linux and WSL today).
- More living-world effects and gameplay uses for time of day and weather.
