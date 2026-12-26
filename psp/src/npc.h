#pragma once

#include "camera.h"
#include "collision.h"
#include "physics.h"
#include "player.h"

// NPCs: skinned, animated characters from data/npcs.pnpc with simple AI.
//   zombie / antlion: chase the player (and rebels, Combine and citizens) and hit them
//   citizen: wander about, run from hostile NPCs
//   combine: armed; shoot the player, rebels, zombies and antlions
//   rebel: armed; follow the player and shoot Combine, zombies and antlions
// They're killed by guns and thrown props, or removed by the tool gun.

#define MAX_NPCS 16
#define NPC_ID_BASE 1000 // CmBox ids for NPCs: NPC_ID_BASE + index

//   minge: a mingebag - runs rings round players, bunny-hops, whacks them with a crowbar, spams and
//          throws props and talks rubbish (through npc_set_minge_handler)
//   tf_red / tf_blue: TF2's mercenaries - they fight the other team and leave players alone
enum { AI_CITIZEN, AI_ZOMBIE, AI_ANTLION, AI_COMBINE, AI_REBEL, AI_MINGE, AI_TF_RED, AI_TF_BLUE };

enum { MINGE_SPAWN, MINGE_THROW, MINGE_CHAT, MINGE_HURT, MINGE_DIED };

// Bug bait: from the first use until the map ends, antlions are on the players' side. Squeezing it makes
// them follow that player (a target index, as in npcs_update); throwing it sends them to the spot.
void npc_bugbait_squeeze(int target);
void npc_bugbait_throw(vec3 at);
int npc_antlions_allied(void);

int npcs_load(void);
int npc_type_count(void);
const char *npc_type_name(int type);
// Some characters are only ragdolls (no animations, not in the NPC list); some can be player models
int npc_type_ragdoll_only(int type);
int npc_type_player_model(int type);
// From the GMod Workshop (npcs.txt game=workshop): listed under Workshop in the spawn menu
int npc_type_workshop(int type);


int npc_spawn(int type, vec3 pos, float yaw); // returns the NPC index or -1
void npc_remove(int i);
void npcs_clear(void);
int npc_active(int i);
int npc_alive_count(void);
// For scripts: a type by its name ("Fast Zombie"; -1 if none), and NPC i: a number that's new for each spawn
// (0 if the slot is empty), what it is and where (0 empty, 1 dead, 2 alive), changing its health or place,
// and a call for each death (the host's NPCs: a client only mirrors them)
int npc_type_find(const char *name);
int npc_serial(int i);
int npc_info(int i, int *type, vec3 *pos, float *yaw, float *health);
void npc_set_health(int i, float health);
void npc_set_pos(int i, vec3 pos);
void npc_set_death_handler(void (*fn)(int npc, int type, vec3 pos));

// Players the NPCs care about (the local player, plus everyone else in multiplayer)
typedef struct {
    vec3 pos;  // feet
    int valid; // 0: absent, dead or noclipping, so ignored
} NpcTarget;

// Advances AI and animation. damage is called when an NPC hits target number `target`.
void npcs_update(Map *m, float dt, const NpcTarget *targets, int num_targets, PhysWorld *phys,
                 void (*damage)(int target, float amount));
void npcs_draw(Map *m, const Camera *cam);
// How far NPCs and ragdolls are drawn, as a multiple of the usual 2200 units (Options > LOD distance)
void npc_set_draw_scale(float scale);
// The weapon NPC i holds, as drawn this frame by npcs_draw: its prop pack name ("_smg1"...) and world
// matrix. 0 if it holds nothing or wasn't drawn. game.c draws it from the prop pack.
int npc_weapon(int i, const char **model_name, ScePspFMatrix4 *world);
// A mingebag's mischief, done by the game: spawn a prop at `at`, throw one near `at` at `target`, or say
// something (chat, or MINGE_HURT: it just got hurt)
void npc_set_minge_handler(void (*act)(int npc, int action, vec3 at, vec3 target));
// Called for every shot an NPC fires (weapon: its prop name), for the game's sound and tracer

void npc_set_shot_handler(void (*shot)(const char *weapon, vec3 from, vec3 to));

// For the player's movement and the guns (other players' puppets get ids PUPPET_ID_BASE + slot)
#define PUPPET_ID_BASE 2000
int npc_boxes(CmBox *out, int max);

// Multiplayer: the host sends NPC states, clients mirror them and only animate
typedef struct {
    uint8_t active, type, seq, dead;
    float pos[3];
    float yaw;
} NpcNet;
void npc_net_get(int i, NpcNet *out);
void npc_net_set(int i, const NpcNet *in);
void npcs_animate(float dt);
// Other players, drawn as their player model (type; -1 or anything without animations: a citizen)
void npc_puppet_set(int slot, int active, int type, vec3 pos, float yaw, float dt);
// The local player's own body (third-person view or corpse): drawn, but not solid and not hit by shots.
// dead: lying on the ground as the game's corpse
void npc_self_set(int active, int dead, int type, vec3 pos, float yaw, float dt);
// A player's character tinted (their Profile colour); slot -1 is the local player's own body
void npc_puppet_tint(int slot, unsigned int abgr);
// Gamemodes (Prop Hunt): a player disguised as a prop isn't drawn as their character (game.c draws the
// prop), and others bump into a box of that size instead (slot -1: your own body)
void npc_puppet_disguise(int slot, int on, float half, float height);
// Where a player's character is drawn (smoothed between network updates); 0 if it isn't there
int npc_puppet_pos(int slot, vec3 *pos, float *yaw);
// Quick chat's gestures (Wave, Salute...), from the NPC pack: how many, their names, whether a character
// can do them (HL2's people and the Combine; not TF2's mercenaries), and starting one on a player's
// character (slot -1: your own, as the third-person view shows it; g -1 stops it). Walking off ends it.
int npc_gesture_count(void);
const char *npc_gesture_name(int g);
int npc_type_can_gesture(int type);
void npc_player_gesture(int slot, int g);

int npc_raycast(vec3 origin, vec3 dir, float max_t, float *t_out);
// Tests: where NPC i is and how it's finding its way (autoload.txt "npcpos")
void npc_nav_debug(int i, char *out, int size);
void npc_damage(int i, float amount);
void npc_damage_dir(int i, float amount, vec3 dv); // dv: velocity kick for the ragdoll if it dies
// Options: NPC thinking off (they stand still) / NPCs ignore players (no targeting or following them)
void npc_set_ai(int disabled, int ignore_players);
// The spawnable prop (props pack model) that cuts zombies in half when it flies into them: the Sawblade
void npc_set_blade_model(int model);
// game.c: a blood spray (a prop hit an NPC)
void game_blood(vec3 at, vec3 dir);

// Ragdolls: dead NPCs fall as ragdolls; they can also be spawned, shot, dragged and frozen.
// Each PSP simulates its own (they aren't sent over the network).
#define MAX_RAGDOLLS 6
#define RAGDOLL_ID_BASE 3000 // undo ids
int npc_ragdolls_available(void); // the NPC pack has ragdoll skeletons
int npc_ragdoll_spawn(int type, vec3 pos, float yaw);
int npc_ragdoll_active(int r);
void npc_ragdoll_remove(int r);
void npc_ragdolls_update(Map *m, float dt, PhysWorld *phys);
int npc_ragdoll_raycast(vec3 origin, vec3 dir, float max_t, float *t_out, int *bone_out);
vec3 npc_ragdoll_point(int r, int bone);
void npc_ragdoll_push(int r, int bone, vec3 dv); // velocity change at one bone (bullets, crowbar)
void npc_ragdoll_drag(int r, int bone, vec3 target, float dt); // physics gun
void npc_ragdoll_freeze(int r, int frozen);
// Inflator: multiplies one bone's size by factor (within limits); returns the new size
float npc_ragdoll_inflate(int r, int bone, float factor);
// Face Poser: a ragdoll's expression (npc_face_name; 0 is its own face). Finger Poser: each hand's pose
// (npc_hand_name; 0 is the natural hand), hand 0 the left, 1 the right. The setters return 0 when the
// character can't (no face to pose, or that expression, or no fingers on that hand).
int npc_face_count(void);
const char *npc_face_name(int i);
int npc_hand_count(void);
const char *npc_hand_name(int i);
int npc_ragdoll_can_face(int r, int face);
int npc_ragdoll_set_face(int r, int face);
int npc_ragdoll_face(int r);
int npc_ragdoll_set_hand(int r, int hand, int pose);
int npc_ragdoll_hand(int r, int hand);
int npc_ragdoll_nearest_hand(int r, vec3 p, float *dist); // -1: it has no hands to pose
void npc_ragdoll_debug(int *startsolid, int *hits, int *asleep);

// Multiplayer ragdolls: the host simulates them all; a client mirrors them (npc_ragdolls_set_remote) and
// asks the host to spawn, drag, freeze, inflate and remove them. A slot's gen (1-255) is new each time
// it gets a ragdoll, so a client can tell a new body from an update to the old one.
#define RAG_NET_MAX_BONES 64
typedef struct {
    uint8_t slot, gen, type, nb;
    uint8_t spawned, face, hand[2];      // face and hands: Face and Finger Poser
    float origin[3];                     // bone 0 at death
    float size;                          // the character's scale
    int16_t pos[RAG_NET_MAX_BONES][3];   // the points at death, from origin, in 1/8 units
    int16_t rot[RAG_NET_MAX_BONES][4];   // the rotations at death (quaternions x 32767)
    uint8_t scale[RAG_NET_MAX_BONES];    // inflator size x 32
    int8_t stump[RAG_NET_MAX_BONES];     // sawblade cuts
} RagInfo;
typedef struct {
    uint8_t slot, gen, nb, flags;        // flags 1: frozen
    float origin[3];                     // bone 0 now
    int16_t pos[RAG_NET_MAX_BONES][3];   // the points now, from origin, in 1/8 units (only nb of them sent)
} RagPose;
void npc_ragdolls_set_remote(int on);
int npc_ragdoll_gen(int r);   // 0 when the slot is empty
int npc_ragdoll_awake(int r); // moving (worth sending often)
void npc_ragdoll_net_info(int r, RagInfo *out);
int npc_ragdoll_net_pose(int r, RagPose *out); // returns its size in bytes
void npc_ragdoll_net_set_info(const RagInfo *in);
void npc_ragdoll_net_set_pose(const RagPose *in);
void npc_ragdoll_net_keep(uint8_t active_mask, const uint8_t *gens);
