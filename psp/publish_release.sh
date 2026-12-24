#!/bin/bash
# Publishes the built EBOOT.PBP as a GitHub release (vX.Y.Z), which is where Options > Updates (src/update.c)
# finds new versions. Only the engine goes up: the game data is built from your own games and never published.
#
# First commit and push the version, and build it (psp/build.sh), then:
#   bash psp/publish_release.sh [--repo OWNER/REPO]
# Needs the GitHub CLI (gh), signed in to an account that can publish to the repo.
# The notes are the version's section of docs/CHANGELOG.md, plus a hidden <!-- data N --> line
# (GAME_DATA_VERSION): a PSP whose data is older doesn't install a release that needs newer data.
# Windows PowerShell: psp/publish_release.ps1 (-Repo OWNER/REPO).
set -euo pipefail

psp="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="Hamuza11/retcons-mod"

while [ $# -gt 0 ]; do
    case "$1" in
        --repo|-Repo)
            [ $# -ge 2 ] || { echo "error: $1 needs OWNER/REPO" >&2; exit 2; }
            repo="$2"
            shift
            ;;
        --repo=*|-Repo=*) repo="${1#*=}" ;;
        -h|--help)
            sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "error: unknown option: $1 (try --help)" >&2; exit 2 ;;
    esac
    shift
done
if [ -z "$repo" ] || [[ "$repo" != */* ]]; then
    echo "error: --repo needs OWNER/REPO" >&2
    exit 2
fi

ver="$(sed -nE 's/^[[:space:]]*#define[[:space:]]+GAME_VERSION[[:space:]]+"([^"]+)".*/\1/p' "$psp/src/version.h" | head -n 1)"
data="$(sed -nE 's/^[[:space:]]*#define[[:space:]]+GAME_DATA_VERSION[[:space:]]+([0-9]+).*/\1/p' "$psp/src/version.h" | head -n 1)"
if [ -z "$ver" ] || [ -z "$data" ]; then
    echo "error: Couldn't read GAME_VERSION and GAME_DATA_VERSION from src/version.h" >&2
    exit 1
fi

# The EBOOT must be this version's build: its version string is stored in it as plain text
eboot="$psp/EBOOT.PBP"
if [ ! -f "$eboot" ]; then
    echo "error: EBOOT.PBP isn't built: build it first (bash psp/build.sh)" >&2
    exit 1
fi
if ! python3 - "$eboot" "$ver" <<'PY'
import sys
blob = open(sys.argv[1], "rb").read()
raise SystemExit(0 if (sys.argv[2] + "\0").encode("ascii") in blob else 1)
PY
then
    echo "error: EBOOT.PBP isn't version ${ver}: build it first (bash psp/build.sh)" >&2
    exit 1
fi

# The release is made from what's on GitHub, so this commit must be pushed to the target repo
branch="$(git -C "$psp" rev-parse --abbrev-ref HEAD)"
head_sha="$(git -C "$psp" rev-parse HEAD)"
remote_sha="$(git -C "$psp" ls-remote "https://github.com/$repo.git" "refs/heads/$branch" | awk 'NR == 1 { print $1 }')"
if [ -z "$remote_sha" ] || [ "$remote_sha" != "$head_sha" ]; then
    echo "error: Push first: the release is made from $repo, and its $branch isn't this commit" >&2
    exit 1
fi
if [ -n "$(git -C "$psp" status --porcelain -- src)" ]; then
    echo "error: src has uncommitted changes: commit and push them first" >&2
    exit 1
fi

# Notes: the version's section of the changelog
changelog="$psp/../docs/CHANGELOG.md"
if ! tr -d '\r' < "$changelog" | grep -qxF "## $ver"; then
    echo "error: docs/CHANGELOG.md has no '## $ver' section" >&2
    exit 1
fi
notes_tmp="$(mktemp "${TMPDIR:-/tmp}/hamadasmod-notes-$ver.XXXXXX.md")"
trap 'rm -f "$notes_tmp"' EXIT
python3 - "$changelog" "$ver" "$data" > "$notes_tmp" <<'PY'
import sys

path, ver, data = sys.argv[1:4]
with open(path, encoding="utf-8") as f:
    lines = [line.rstrip("\r") for line in f.read().splitlines()]
start = lines.index(f"## {ver}") + 1
body = []
for line in lines[start:]:
    if line.startswith("## "):
        break
    body.append(line)
notes = "\n".join(body).strip() + (
    "\n\nOnly the game itself (EBOOT.PBP): Options > Updates on a PSP installs it. "
    "The game data is built on a PC from your own games; see the README.\n\n"
    f"<!-- data {data} -->\n")
sys.stdout.write(notes)
PY

if ! command -v gh >/dev/null 2>&1; then
    echo "error: GitHub CLI (gh) is not installed: install it from https://cli.github.com and sign in" >&2
    exit 1
fi

gh release create "v$ver" "$eboot" --repo "$repo" --target "$branch" --title "Hamada's Mod $ver" \
    --notes-file "$notes_tmp"
rm -f "$notes_tmp"
trap - EXIT
kb="$(awk -v n="$(stat -c %s "$eboot")" 'BEGIN { printf "%.0f", n / 1024 }')"
echo "Published v$ver (${kb} KB) to https://github.com/$repo/releases"
