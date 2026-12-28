#pragma once

// Shown in the main menu's corner. Bump it with every release: the last number for fixes, the middle
// one for new features (shared by the PS2 and PSP versions)
#define GAME_VERSION "2.2.0"  // 2.2.0: Spawn menu search, favourites and Starter Builds; L throw; scope toggle; Controls page

// The newest "What's new" note on the main menu (menu.c). Bump it when the note or the features it names
// change, so that players who saw an older note get the new one once.
#define GAME_WHATS_NEW 1

// The game data this engine reads. Bump it when the converter changes the data so that an older engine
// or older data stops working: Options > Updates then won't install a release that needs newer data (its
// GitHub notes carry <!-- data N -->, written by publish_release.sh or publish_release.ps1), since data is
// built on a PC.
#define GAME_DATA_VERSION 4  // 4: PMAP v7 spatial PVS bits; 1.19 reads old PMAP v5/v6 and RPKZ/raw too
