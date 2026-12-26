#!/usr/bin/env python3
"""Two-peer Build Together end-to-end test (PPSSPPHeadless ad-hoc emulation).

This is a manual/emulator regression test, not part of test_ram.py. It starts two
PPSSPPHeadless instances (a PSP host and a PSP client) and checks the blueprint
capture/place, local-save upload, shared library, blocked access, Pause > Saves
host build download and world sync flows through the real game UI/commands.

Prerequisites: a built psp/EBOOT.PBP, PPSSPPHeadless with its assets and base
NAND, and tools/tests/make_smoke_data.py. Missing prerequisites print SKIP and
exit 0 unless --require is passed.

Paths can be overridden with:
  PPSSPP_HEADLESS  path to PPSSPPHeadless (its ppsspp root is taken from it)
  EMU_HOME         emulator home containing app/ppsspp and state/memstick
                   (default: ~/emu)
  PPSSPP_NAND      base PSP NAND folder (default: $EMU_HOME/state/memstick/PSP/NAND)
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EBOOT = ROOT / "psp" / "EBOOT.PBP"
SMOKE = ROOT / "tools" / "tests" / "make_smoke_data.py"

SUBPROCESS_TIMEOUT = 70  # wall-clock seconds for each peer
PEER_START_DELAY = 0.3   # let the host's ad-hoc server bind first


def find_prerequisites():
    """Return (headless, ppsspp_dir, assets_dir, nand, font, font_bold, missing)."""
    emu_home = Path(os.environ.get("EMU_HOME", "~/emu")).expanduser()
    if os.environ.get("PPSSPP_HEADLESS"):
        headless = Path(os.environ["PPSSPP_HEADLESS"]).expanduser()
    else:
        headless = emu_home / "app" / "ppsspp" / "bin" / "PPSSPPHeadless"
    ppsspp_dir = headless.parent.parent
    assets_dir = ppsspp_dir / "bin" / "assets"
    font = assets_dir / "Roboto_Condensed-Regular.ttf"
    font_bold = assets_dir / "Roboto_Condensed-Bold.ttf"
    nand = Path(os.environ.get("PPSSPP_NAND", str(emu_home / "state" / "memstick" / "PSP" / "NAND"))).expanduser()

    missing = []
    if not headless.exists():
        missing.append(f"PPSSPPHeadless not found at {headless} (set PPSSPP_HEADLESS or EMU_HOME)")
    if not EBOOT.exists():
        missing.append(f"EBOOT.PBP not found at {EBOOT} (run: bash psp/build.sh)")
    if not font.exists():
        missing.append(f"font not found at {font}")
    if not font_bold.exists():
        missing.append(f"bold font not found at {font_bold}")
    if not SMOKE.exists():
        missing.append(f"smoke data generator not found at {SMOKE}")
    if not nand.is_dir():
        missing.append(f"base NAND not found at {nand} (set PPSSPP_NAND or EMU_HOME)")
    return headless, ppsspp_dir, assets_dir, nand, font, font_bold, missing


def build_fixture_text():
    """16 crates in two welded rows (15 joints); plain Build text is 2639 bytes."""
    lines = ["PSPSANDBOX BUILD 1", "map testroom", "origin 0.00 0.00 4.00 0.00"]
    positions = [(-140 + c * 40, -20 + r * 40, 16) for r in range(2) for c in range(8)]
    for x, y, z in positions:
        lines.append(
            f"prop 00000000 10.00 0 0 {x:.2f} {y:.2f} {z:.2f} "
            "0.00000 0.00000 0.00000 1.00000 Core|Crate"
        )

    def weld(a, b, la, lb):
        lines.append(
            "joint 0 %d %d %s %s 0 0 0 1 0 0 0 0 0 0 0 0 0 0 0 0 0" % (a, b, la, lb)
        )

    for r in range(2):
        for c in range(7):
            a = r * 8 + c
            weld(a, a + 1, "-20.00 0.00 0.00", "20.00 0.00 0.00")
    weld(0, 8, "0.00 -20.00 0.00", "0.00 20.00 0.00")
    return "\n".join(lines) + "\n"


def schedule(suite, loss):
    """Autoload scripts and emulator timings. Loss runs give transfers more time."""
    if suite == "capture":
        if loss > 0:
            host = (
                "testroom -128 0 8 0 0\n"
                "lockinput\n"
                "host\n"
                "loadhere crates\n"
                "after 13 cleanup\n"
                "after 21 autosave afterplace\n"
                "after 24 bpstatus host\n"
            )
            client = (
                "joinadhoc\n"
                "lockinput\n"
                "tool 27\n"
                "after 3 bptool 0\n"
                "after 8 bpsave\n"
                "after 15 bptool 0\n"
                "after 21 bpstatus client\n"
            )
            return host, client, 27, 26.0
        host = (
            "testroom -128 0 8 0 0\n"
            "lockinput\n"
            "host\n"
            "loadhere crates\n"
            "after 10 cleanup\n"
            "after 16 autosave afterplace\n"
            "after 17 bpstatus host\n"
        )
        client = (
            "joinadhoc\n"
            "lockinput\n"
            "tool 27\n"
            "after 3 bptool 0\n"
            "after 6 bpsave\n"
            "after 11 bptool 0\n"
            "after 14 bpstatus client\n"
        )
        return host, client, 19, 18.0

    if suite == "shared":
        return (
            "testroom -128 0 8 0 0\nlockinput\nhost\nloadhere crates\n"
            "after 10 cleanup\nafter 20 bpstatus host\nafter 21 autosave shareplace\n",
            "joinadhoc\nlockinput\ntool 27\nafter 3 bptool 0\nafter 6 bpsave\nafter 9 bpshares\n"
            "after 11 bptake 0\nafter 14 bptool 0\nafter 15.5 bpcancel\nafter 17 bpdownload\n"
            "after 20 bpstatus client\n",
            25.0, 21.0,
        )
    if suite == "denied":
        return (
            "testroom -128 0 8 0 0\nlockinput\nhost\nloadhere crates\n"
            "after 2 bpaccess 2\nafter 10 bpstatus host\n",
            "joinadhoc\nlockinput\ntool 27\nafter 4 bptool 0\nafter 7 bpsave\nafter 11 bpstatus client\n",
            20.0, 14.0,
        )
    if suite == "world":
        return (
            "testroom -128 0 8 0 0\nlockinput\nhost\nafter 3 world hour 21\n"
            "after 4 world weather 3\nafter 8 worldstatus host\n",
            "joinadhoc\nlockinput\nafter 11 worldstatus client\n",
            18.0, 14.0,
        )
    if suite == "download":
        return (
            "testroom -128 0 8 0 0\nlockinput\nhost\nloadhere crates\nafter 8 bpstatus host\n",
            "joinadhoc\nlockinput\nafter 2 pause saves\nafter 3 hold 4000\nafter 3.2 hold 0\n"
            "after 11 bpstatus client\n",
            17.0, 10.0,
        )

    # The client Saves page has "+ Download host build" on row 0, so press Down once before X to pick
    # the first local save for upload.
    if loss > 0:
        host = (
            "testroom -128 0 8 0 0\n"
            "lockinput\n"
            "host\n"
            "after 22 bpstatus host\n"
            "after 23 autosave uploadplace\n"
        )
        client = (
            "joinadhoc\n"
            "lockinput\n"
            "tool 27\n"
            "after 2 pause saves\n"
            "after 3 hold 40\n"
            "after 3.1 hold 0\n"
            "after 3.2 hold 4000\n"
            "after 3.3 hold 0\n"
            "after 8 bpstatus upload\n"
            "after 12 bptool 0\n"
            "after 17 bpstatus client\n"
        )
        return host, client, 26, 25.0
    host = (
        "testroom -128 0 8 0 0\n"
        "lockinput\n"
        "host\n"
        "after 14 bpstatus host\n"
        "after 15 autosave uploadplace\n"
    )
    client = (
        "joinadhoc\n"
        "lockinput\n"
        "tool 27\n"
        "after 2 pause saves\n"
        "after 3 hold 40\n"
        "after 3.1 hold 0\n"
        "after 3.2 hold 4000\n"
        "after 3.3 hold 0\n"
        "after 7 bpstatus upload\n"
        "after 8 bptool 0\n"
        "after 11 bpstatus client\n"
    )
    return host, client, 18, 17.0


class Checks:
    def __init__(self, suite):
        self.suite = suite
        self.passed = 0
        self.failed = 0

    def check(self, name, ok, detail=""):
        if ok:
            self.passed += 1
            print(f"PASS  [{self.suite}] {name}")
        else:
            self.failed += 1
            suffix = f" -- {detail}" if detail else ""
            print(f"FAIL  [{self.suite}] {name}{suffix}")


def read_status(ms, filename):
    """Parse data/<filename>.txt written by the bpstatus dev command."""
    path = ms / "PSP" / "GAME" / "GMODPSP" / "data" / filename
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    out = {}
    body, sep, note = raw.partition(" note=")
    for item in body.split():
        if "=" in item:
            k, v = item.split("=", 1)
            out[k] = v
    if sep:
        out["note"] = note
    elif "note" not in out:
        # Fallback: the last field is note and may contain spaces.
        m = re.search(r"(?:^|\s)note=(.*)$", raw)
        if m:
            out["note"] = m.group(1)
    return out


def read_build_counts(path):
    if not path.exists():
        return 0, 0
    text = path.read_text(encoding="utf-8", errors="replace")
    props = sum(1 for line in text.splitlines() if line.startswith("prop "))
    joints = sum(1 for line in text.splitlines() if line.startswith("joint "))
    return props, joints


def prepare_suite(suite_dir, suite, fixture_text, host_autoload, client_autoload, prereqs, loss, checks):
    _, _, _, nand, font, font_bold, _ = prereqs
    suite_dir.mkdir(parents=True, exist_ok=True)
    # In the upload flow only the client has the save; the host has no crates_local.build.
    for who, autoload in (("host", host_autoload), ("client", client_autoload)):
        ms = suite_dir / f"ms_{who}"
        game = ms / "PSP" / "GAME" / "GMODPSP"
        data = game / "data"
        data.mkdir(parents=True, exist_ok=True)
        (ms / "PSP").mkdir(parents=True, exist_ok=True)
        shutil.copytree(nand, ms / "PSP" / "NAND")
        try:
            proc = subprocess.run(
                [sys.executable, str(SMOKE), str(data), "--font", str(font), "--font-bold", str(font_bold), "--no-autoload"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120,
                cwd=str(ROOT),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            checks.check("fixture generator ran", False, str(exc))
            return False
        checks.check(f"{who} fixture generator ran", proc.returncode == 0,
                     (proc.stdout or "").strip()[-300:])
        if proc.returncode != 0:
            return False
        shutil.copyfile(EBOOT, game / "EBOOT.PBP")
        saves = data / "saves"
        saves.mkdir(exist_ok=True)
        if suite in ("capture", "shared", "denied", "download"):
            (saves / "crates.build").write_text(fixture_text, encoding="utf-8")
        elif who == "client":
            (saves / "crates_local.build").write_text(fixture_text, encoding="utf-8")
        else:
            (saves / "crates_local.build").unlink(missing_ok=True)
        (data / "autoload.txt").write_text(autoload, encoding="utf-8")

    (suite_dir / "network.ini").write_text(
        "[Network]\nproAdhocServer = 127.0.0.1\nAdhocServerRelayMode = 0\n", encoding="utf-8"
    )
    (suite_dir / "sync").write_bytes(bytes(4096))
    return True


def peer_command(prereqs, suite_dir, who, idx, loss, emulated, screenshot_at):
    headless, ppsspp_dir, _, nand, _, _, _ = prereqs
    ms = suite_dir / f"ms_{who}"
    cmd = [
        str(headless), "--graphics=software",
        "--memstick=" + str(ms),
        "--nand=" + str(ms / "PSP" / "NAND"),
        "--appendconfig=" + str(suite_dir / "network.ini"),
        f"--instance={idx}", f"--nickname=PPSSPP{idx}",
        "--realtime", "--lag-sync",
        "--sync-file=" + str(suite_dir / "sync"), "--sync-count=2",
        "--timeout-emulated=" + str(emulated),
        "--timeout-wall=60",
        "--screenshot-at=%.1f:%s" % (screenshot_at, suite_dir / f"{who}.png"),
    ]
    if loss > 0:
        cmd.append(f"--adhoc-loss={loss}")
    if idx == 1:
        cmd.append("--adhoc-server")
    cmd.append(str(ms / "PSP" / "GAME" / "GMODPSP"))
    return cmd


def run_peer(prereqs, suite_dir, who, idx, loss, emulated, screenshot_at, env):
    headless, ppsspp_dir, _, _, _, _, _ = prereqs
    cmd = peer_command(prereqs, suite_dir, who, idx, loss, emulated, screenshot_at)
    log_path = suite_dir / f"{who}.log"
    rc = None
    output = ""
    try:
        proc = subprocess.run(
            cmd, cwd=str(ppsspp_dir), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=SUBPROCESS_TIMEOUT,
        )
        rc = proc.returncode
        output = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        rc = "killed (timeout)"
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
    except OSError as exc:
        rc = f"error: {exc}"
    log_path.write_text("CMD: " + " ".join(cmd) + "\n\n" + output, encoding="utf-8")
    return who, rc, output, log_path


def run_peers(prereqs, suite_dir, loss, emulated, screenshot_at, checks):
    headless, ppsspp_dir, _, _, _, _, _ = prereqs
    env = dict(os.environ)
    lib_paths = [str(ppsspp_dir / "lib"), str(ppsspp_dir / "shared" / "lib")]
    old_ld = env.get("LD_LIBRARY_PATH")
    if old_ld:
        lib_paths.append(old_ld)
    env["LD_LIBRARY_PATH"] = ":".join(lib_paths)

    with ThreadPoolExecutor(max_workers=2) as pool:
        host_future = pool.submit(
            run_peer, prereqs, suite_dir, "host", 1, loss, emulated, screenshot_at, env
        )
        time.sleep(PEER_START_DELAY)
        client_future = pool.submit(
            run_peer, prereqs, suite_dir, "client", 2, loss, emulated, screenshot_at, env
        )
        results = [host_future.result(), client_future.result()]
    for who, rc, output, log_path in results:
        ok = rc == 0
        detail = f"rc={rc}, log={log_path}"
        if not ok and output:
            detail += " | " + output.strip().splitlines()[-1][:160]
        checks.check(f"{who} PPSSPP exited cleanly", ok, detail)


def run_capture(suite_dir, fixture_text, prereqs, loss, checks):
    host_autoload, client_autoload, emulated, shot = schedule("capture", loss)
    if not prepare_suite(suite_dir, "capture", fixture_text, host_autoload, client_autoload,
                         prereqs, loss, checks):
        return
    run_peers(prereqs, suite_dir, loss, emulated, shot, checks)

    host_data = suite_dir / "ms_host" / "PSP" / "GAME" / "GMODPSP" / "data"
    client_data = suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data"
    client_save = client_data / "saves" / "Blueprint 1.build"
    host_cache = host_data / "bp_host_1.tmp"
    checks.check("client saved Blueprint 1.build", client_save.exists(), str(client_save))
    checks.check("host cached bp_host_1.tmp", host_cache.exists(), str(host_cache))
    if client_save.exists() and host_cache.exists():
        checks.check("client save is byte-identical to host cache",
                     client_save.read_bytes() == host_cache.read_bytes(),
                     f"client={client_save.stat().st_size} host={host_cache.stat().st_size}")

    cs = read_status(suite_dir / "ms_client", "client.txt")
    hs = read_status(suite_dir / "ms_host", "host.txt")
    checks.check("client status bp_active=1", cs.get("bp_active") == "1", str(cs))
    checks.check("client status bp_net=1", cs.get("bp_net") == "1", str(cs))
    checks.check("client note says Loaded 16 props", "Loaded 16 props" in cs.get("note", ""), str(cs.get("note")))
    checks.check("host status owned1=16", hs.get("owned1") == "16", str(hs))
    checks.check("host status peers=1", hs.get("peers") == "1", str(hs))
    props, joints = read_build_counts(host_data / "saves" / "afterplace.build")
    checks.check("afterplace.build has 16 props", props == 16, f"found {props}")
    checks.check("afterplace.build has 15 joints", joints == 15, f"found {joints}")


def run_upload(suite_dir, fixture_text, prereqs, loss, checks):
    host_autoload, client_autoload, emulated, shot = schedule("upload", loss)
    if not prepare_suite(suite_dir, "upload", fixture_text, host_autoload, client_autoload,
                         prereqs, loss, checks):
        return
    host_data = suite_dir / "ms_host" / "PSP" / "GAME" / "GMODPSP" / "data"
    client_data = suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data"
    checks.check("client has crates_local.build (2639 bytes)",
                 (client_data / "saves" / "crates_local.build").exists() and
                 (client_data / "saves" / "crates_local.build").stat().st_size == len(fixture_text),
                 str(client_data / "saves" / "crates_local.build"))
    checks.check("host does not have the client local save",
                 not (host_data / "saves" / "crates_local.build").exists())

    run_peers(prereqs, suite_dir, loss, emulated, shot, checks)

    us = read_status(suite_dir / "ms_client", "upload.txt")
    cs = read_status(suite_dir / "ms_client", "client.txt")
    hs = read_status(suite_dir / "ms_host", "host.txt")
    checks.check("upload status bp_active=1", us.get("bp_active") == "1", str(us))
    checks.check("upload status bp_net=1", us.get("bp_net") == "1", str(us))
    checks.check("client note says Loaded 16 props", "Loaded 16 props" in cs.get("note", ""), str(cs.get("note")))
    checks.check("host status bodies=16", hs.get("bodies") == "16", str(hs))
    checks.check("host status owned1=16", hs.get("owned1") == "16", str(hs))
    checks.check("host status peers=1", hs.get("peers") == "1", str(hs))
    props, joints = read_build_counts(host_data / "saves" / "uploadplace.build")
    checks.check("uploadplace.build has 16 props", props == 16, f"found {props}")
    checks.check("uploadplace.build has 15 joints", joints == 15, f"found {joints}")

    # Upload scratch files must be gone; only the host's cached copy and the shared-library entry may remain.
    host_temps = {p.name for p in host_data.glob("*.tmp")}
    checks.check("host has no leftover upload/receive temp files",
                 host_temps <= {"bp_host_1.tmp", "bp_share_0.tmp"}, f"found {sorted(host_temps)}")
    checks.check("host added the upload to its shared library", (host_data / "bp_share_0.tmp").exists())
    client_temps = {p.name for p in client_data.glob("*.tmp")}
    checks.check("client has no leftover temp files", not client_temps, f"found {sorted(client_temps)}")


def run_shared(suite_dir, fixture_text, prereqs, checks):
    host_autoload, client_autoload, emulated, shot = schedule("shared", 0)
    if not prepare_suite(suite_dir, "shared", fixture_text, host_autoload, client_autoload,
                         prereqs, 0, checks):
        return
    run_peers(prereqs, suite_dir, 0, emulated, shot, checks)

    host_data = suite_dir / "ms_host" / "PSP" / "GAME" / "GMODPSP" / "data"
    client_data = suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data"
    hs = read_status(suite_dir / "ms_host", "host.txt")
    cs = read_status(suite_dir / "ms_client", "client.txt")
    checks.check("host status shares=1", hs.get("shares") == "1", str(hs))
    checks.check("host status owned1=16", hs.get("owned1") == "16", str(hs))
    checks.check("host status peers=1", hs.get("peers") == "1", str(hs))
    checks.check("client status shares=1", cs.get("shares") == "1", str(cs))
    checks.check("host shared library has bp_share_0.tmp", (host_data / "bp_share_0.tmp").exists(),
                 str(host_data / "bp_share_0.tmp"))
    props, joints = read_build_counts(host_data / "saves" / "shareplace.build")
    checks.check("shareplace.build has 16 props", props == 16, f"found {props}")
    checks.check("shareplace.build has 15 joints", joints == 15, f"found {joints}")
    host_build = client_data / "saves" / "Host Build 1.build"
    checks.check("client saved Host Build 1.build", host_build.exists(), str(host_build))
    if host_build.exists():
        props, joints = read_build_counts(host_build)
        checks.check("Host Build 1.build has 16 props", props == 16, f"found {props}")
        checks.check("Host Build 1.build has 15 joints", joints == 15, f"found {joints}")


def run_denied(suite_dir, fixture_text, prereqs, checks):
    host_autoload, client_autoload, emulated, shot = schedule("denied", 0)
    if not prepare_suite(suite_dir, "denied", fixture_text, host_autoload, client_autoload,
                         prereqs, 0, checks):
        return
    run_peers(prereqs, suite_dir, 0, emulated, shot, checks)

    host_data = suite_dir / "ms_host" / "PSP" / "GAME" / "GMODPSP" / "data"
    client_data = suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data"
    hs = read_status(suite_dir / "ms_host", "host.txt")
    cs = read_status(suite_dir / "ms_client", "client.txt")
    checks.check("host access=2 (Nobody)", hs.get("access") == "2", str(hs))
    checks.check("host has no client-owned props", hs.get("owned1") == "0", str(hs))
    checks.check("client note says blueprints are blocked",
                 "blocked blueprints" in cs.get("note", ""), str(cs.get("note")))
    checks.check("client did not save a blueprint",
                 not (client_data / "saves" / "Blueprint 1.build").exists())
    checks.check("host did not cache a client blueprint", not (host_data / "bp_host_1.tmp").exists())


def run_download(suite_dir, fixture_text, prereqs, checks):
    host_autoload, client_autoload, emulated, shot = schedule("download", 0)
    if not prepare_suite(suite_dir, "download", fixture_text, host_autoload, client_autoload,
                         prereqs, 0, checks):
        return
    run_peers(prereqs, suite_dir, 0, emulated, shot, checks)

    client_data = suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data"
    hs = read_status(suite_dir / "ms_host", "host.txt")
    build = client_data / "saves" / "Host Build 1.build"
    checks.check("host status bodies=16", hs.get("bodies") == "16", str(hs))
    checks.check("host status owned1=0", hs.get("owned1") == "0", str(hs))
    checks.check("client Pause > Saves downloaded Host Build 1.build", build.exists(), str(build))
    if build.exists():
        props, joints = read_build_counts(build)
        checks.check("Host Build 1.build has 16 props", props == 16, f"found {props}")
        checks.check("Host Build 1.build has 15 joints", joints == 15, f"found {joints}")


def run_world(suite_dir, fixture_text, prereqs, checks):
    host_autoload, client_autoload, emulated, shot = schedule("world", 0)
    if not prepare_suite(suite_dir, "world", fixture_text, host_autoload, client_autoload,
                         prereqs, 0, checks):
        return
    run_peers(prereqs, suite_dir, 0, emulated, shot, checks)

    host_world = (suite_dir / "ms_host" / "PSP" / "GAME" / "GMODPSP" / "data" / "host.txt")
    client_world = (suite_dir / "ms_client" / "PSP" / "GAME" / "GMODPSP" / "data" / "client.txt")
    host_text = host_world.read_text(encoding="utf-8", errors="replace").strip() if host_world.exists() else ""
    client_text = client_world.read_text(encoding="utf-8", errors="replace").strip() if client_world.exists() else ""
    checks.check("host world is hour=21.00 cycle=0 weather=3",
                 host_text == "hour=21.00 cycle=0 weather=3", host_text)
    checks.check("client received host world state",
                 client_text == "hour=21.00 cycle=0 weather=3", client_text)


def main():
    parser = argparse.ArgumentParser(description="Two-peer PPSSPPHeadless Build Together test")
    parser.add_argument("--suite", choices=("capture", "upload", "shared", "denied", "download", "world", "all"),
                        default="all", help="which blueprint flow to run (default: all)")
    parser.add_argument("--loss", type=int, default=0, metavar="N",
                        help="pass --adhoc-loss=N and stretch timings for retries (default: 0)")
    parser.add_argument("--require", action="store_true",
                        help="exit non-zero instead of skipping when prerequisites are missing")
    parser.add_argument("--keep", action="store_true", help="keep the temporary test root")
    args = parser.parse_args()
    if args.loss < 0 or args.loss > 100:
        parser.error("--loss must be between 0 and 100")

    prereqs = find_prerequisites()
    missing = prereqs[-1]
    if missing:
        print("SKIP  Build Together two-peer test: missing prerequisites:")
        for item in missing:
            print("  - " + item)
        return 2 if args.require else 0

    fixture_text = build_fixture_text()
    # Keep the inline upload fixture at its known size, so a typo in the fixture is caught.
    if len(fixture_text.encode("utf-8")) != 2639:
        print("ERROR fixture text is %d bytes, expected 2639" % len(fixture_text.encode("utf-8")))
        return 1

    temp_root = Path(tempfile.mkdtemp(prefix="bpnet_"))
    print("Test root:", temp_root)
    suites = ["capture", "upload", "shared", "denied", "download", "world"] if args.suite == "all" else [args.suite]
    total_passed = total_failed = 0
    try:
        for suite in suites:
            print(f"\n=== {suite} flow" + (f" (loss {args.loss}%)" if args.loss else "") + " ===")
            checks = Checks(suite)
            suite_dir = temp_root / suite
            if suite == "capture":
                run_capture(suite_dir, fixture_text, prereqs, args.loss, checks)
            elif suite == "upload":
                run_upload(suite_dir, fixture_text, prereqs, args.loss, checks)
            elif suite == "shared":
                run_shared(suite_dir, fixture_text, prereqs, checks)
            elif suite == "denied":
                run_denied(suite_dir, fixture_text, prereqs, checks)
            elif suite == "download":
                run_download(suite_dir, fixture_text, prereqs, checks)
            else:
                run_world(suite_dir, fixture_text, prereqs, checks)
            print(f"SUMMARY [{suite}] {checks.passed} passed, {checks.failed} failed")
            total_passed += checks.passed
            total_failed += checks.failed
    finally:
        if args.keep:
            print("Kept test root:", temp_root)
        else:
            shutil.rmtree(temp_root, ignore_errors=True)
    print(f"\nTOTAL  {total_passed} passed, {total_failed} failed")
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
