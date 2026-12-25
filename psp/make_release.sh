#!/bin/bash
# Builds release/PSP/GAME/HamadasMod/ (EBOOT.PBP + data/), laid out the way a PSP memory stick or PPSSPP
# expects. Files are hard links to the build's own (no extra disk space); the PS2-only NPC pack and saves
# are left out. Copy the release/PSP folder onto the memory stick / PPSSPP's folder, merging with any PSP
# folder there.
#
#   bash psp/make_release.sh              everything (release/)
#   bash psp/make_release.sh --dev        the development build (release_dev/): only the maps in dev_maps.txt,
#                                         under 500 MB, quicker to copy to a PSP and to test with. Everything
#                                         else is the same as a release.
#   bash psp/make_release.sh --update     an update for an install you already have (update/): the game and
#                                         only the data that changed since the last release or update folder
#                                         was made here, or since --since DATE. Copy it over the install the
#                                         same way: it replaces just those files.
#   --since DATE (e.g. 2026-10-16)        what changed since that date or time
#   --folder NAME                         the game's folder on the memory stick (HamadasMod; RetconsMod or
#                                         PSPSandbox for an older install, so an update lands on top of it)
#   --max-mb N                            the size to warn over in --dev (default 500)
# Windows PowerShell: psp/make_release.ps1 takes -Dev, -Update, -Since, -Folder and -MaxMB.
set -euo pipefail

psp="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dev=0
update=0
since=""
folder="HamadasMod"
max_mb=500

usage() {
    sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dev|-Dev) dev=1 ;;
        --update|-Update) update=1 ;;
        --since|-Since)
            [ $# -ge 2 ] || { echo "error: $1 needs a date" >&2; exit 2; }
            since="$2"
            shift
            ;;
        --since=*|-Since=*) since="${1#*=}" ;;
        --folder|-Folder)
            [ $# -ge 2 ] || { echo "error: $1 needs a folder name" >&2; exit 2; }
            folder="$2"
            shift
            ;;
        --folder=*|-Folder=*) folder="${1#*=}" ;;
        --max-mb|-MaxMB)
            [ $# -ge 2 ] || { echo "error: $1 needs a number of MB" >&2; exit 2; }
            max_mb="$2"
            shift
            ;;
        --max-mb=*|-MaxMB=*) max_mb="${1#*=}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown option: $1 (try --help)" >&2; exit 2 ;;
    esac
    shift
done
case "$max_mb" in
    ''|*[!0-9]*) echo "error: --max-mb needs a whole number of MB" >&2; exit 2 ;;
esac
if [ -z "$folder" ] || [[ "$folder" == */* ]]; then
    echo "error: --folder needs a single folder name" >&2
    exit 2
fi

if [ "$update" = 1 ]; then
    name="update"
elif [ "$dev" = 1 ]; then
    name="release_dev"
else
    name="release"
fi
out="$psp/$name/PSP/GAME/$folder"
# When a release, development build or update folder was last made: an update takes what changed after it
stamp="$psp/release.stamp"
started="$(date +%Y-%m-%dT%H:%M:%S%:z)"

if [ "$update" = 1 ] && [ -z "$since" ]; then
    if [ ! -f "$stamp" ]; then
        echo "error: No release or update folder made here yet to compare with: give --since DATE (e.g. --since 2026-10-16)" >&2
        exit 1
    fi
    since="$(tr -d '\r\n' < "$stamp")"
fi
since_epoch=""
if [ -n "$since" ]; then
    # GNU date also reads the fractional seconds in a stamp written by the PowerShell script
    since_clean="$(printf '%s' "$since" | sed -E 's/\.[0-9]+([+-][0-9]{2}:[0-9]{2}|Z)$/\1/')"
    if ! since_epoch="$(date -d "$since_clean" +%s 2>/dev/null)"; then
        echo "error: invalid date for --since: $since" >&2
        exit 1
    fi
fi

for f in EBOOT.PBP CONTROLS.txt; do
    if [ ! -f "$psp/$f" ]; then
        echo "error: psp/$f is missing (build it first: bash psp/build.sh)" >&2
        exit 1
    fi
done
if [ ! -d "$psp/data" ]; then
    echo "error: psp/data is missing (build the data first: bash tools/rebuild_all.sh)" >&2
    exit 1
fi

if [ -d "$psp/$name" ]; then
    rm -rf "$psp/$name"
fi
mkdir -p "$out"

# The development build's maps: one name per line (# comments)
maps=()
if [ "$dev" = 1 ]; then
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%%#*}"
        line="$(printf '%s' "$line" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
        if [ -n "$line" ]; then
            maps+=("$line")
        fi
    done < "$psp/dev_maps.txt"
fi
in_maps() {
    local m
    for m in "${maps[@]}"; do
        if [ "$m" = "$1" ]; then
            return 0
        fi
    done
    return 1
}

# A map's files are name.pmap, name.low.pmap, name.ppak, name.low.ppak and name.pnav (its NPC node graph)
wanted() {
    local src="$1" rel="$2" dir base mtime
    if [ "$update" = 1 ]; then
        mtime="$(stat -c %Y "$src")"
        [ "$mtime" -gt "$since_epoch" ]
        return
    fi
    dir="${rel%/*}"
    if [ "$dev" = 1 ] && [ "$dir" = "data/maps" ]; then
        base="${rel##*/}"
        case "$base" in
            *.pmap|*.ppak|*.pnav) ;;
            *) return 0 ;;  # workshop.txt, the Workshop maps' list
        esac
        base="${base%.*}"
        if [[ "$base" == *.low ]]; then
            base="${base%.low}"
        fi
        in_maps "$base"
        return
    fi
    return 0
}

# Your own saves and test files stay out: a fresh install starts with default settings, no achievements, no
# saved builds (data/saves), no servers added, and no PC-side build manifests or cache files
skip_names=(npcs.ps2.pnpc settings.cfg achievements.cfg autoload.txt servers.cfg update.log achievements.tmp)
skipped() {
    local n
    for n in "${skip_names[@]}"; do
        if [ "$1" = "$n" ]; then
            return 0
        fi
    done
    case "$1" in
        *.manifest.json|.bspconv-cache.json) return 0 ;;
    esac
    [[ "$2" == data/saves || "$2" == data/saves/* ]]
}

link() {
    mkdir -p "$(dirname "$2")"
    ln "$1" "$2" 2>/dev/null || cp "$1" "$2"
}

link "$psp/EBOOT.PBP" "$out/EBOOT.PBP"
link "$psp/CONTROLS.txt" "$out/CONTROLS.txt"
data="$psp/data"
while IFS= read -r -d '' src; do
    rel="${src#"$data"/}"
    if skipped "${rel##*/}" "data/$rel"; then
        continue
    fi
    if ! wanted "$src" "data/$rel"; then
        continue
    fi
    link "$src" "$out/data/$rel"
done < <(find "$data" -type f -print0 | sort -z)

printf '%s\n' "$started" > "$stamp"

files=()
while IFS= read -r -d '' f; do
    files+=("$f")
done < <(find "$out" -type f -print0 | sort -z)
count=${#files[@]}
total=0
for f in "${files[@]}"; do
    total=$((total + $(stat -c %s "$f")))
done
mb="$(awk -v n="$total" 'BEGIN { printf "%.0f", n / 1048576 }')"
printf '%s files, %s MB in %s\n' "$count" "$mb" "$out"

if [ "$update" = 1 ]; then
    printf 'Changed since %s:\n' "$(date -d "@$since_epoch" '+%Y-%m-%d %H:%M')"
    map_count=0
    map_bytes=0
    for f in "${files[@]}"; do
        rel="${f#"$out"/}"
        size="$(stat -c %s "$f")"
        if [ "${rel%/*}" = "data/maps" ]; then
            map_count=$((map_count + 1))
            map_bytes=$((map_bytes + size))
        else
            kb="$(awk -v n="$size" 'BEGIN { printf "%.0f", n / 1024 }')"
            printf '  %-28s %8s KB\n' "$rel" "$kb"
        fi
    done
    if [ "$map_count" -gt 0 ]; then
        map_mb="$(awk -v n="$map_bytes" 'BEGIN { printf "%.0f", n / 1048576 }')"
        printf '  data/maps: %d files, %s MB\n' "$map_count" "$map_mb"
    fi
    printf 'Copy update/PSP onto the memory stick, merging it with the PSP folder there, so PSP/GAME/%s gets these files.\n' "$folder"
fi

if [ "$dev" = 1 ]; then
    have=0
    if [ -d "$out/data/maps" ]; then
        have=$(find "$out/data/maps" -maxdepth 1 -type f -name '*.pmap' ! -name '*.low.pmap' | wc -l | tr -d ' ')
    fi
    printf '%d of the %d maps in dev_maps.txt\n' "$have" "${#maps[@]}"
    if [ "$have" -lt "${#maps[@]}" ]; then
        missing=()
        for m in "${maps[@]}"; do
            if [ ! -f "$out/data/maps/$m.pmap" ]; then
                missing+=("$m")
            fi
        done
        joined="$(printf '%s, ' "${missing[@]}")"
        printf 'Not converted: %s\n' "${joined%, }"
    fi
    if [ "$total" -gt $((max_mb * 1048576)) ]; then
        printf 'Over %s MB: take some maps out of dev_maps.txt\n' "$max_mb"
    fi
fi
