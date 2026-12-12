"""Open a replay in Age of Empires IV (Steam on Linux), to watch it or to record every unit for the battle viewer.

Usage: play_replay.py [replay.rec] [--record] [--monitor HDMI-0]      default: newest replay, watch at normal speed

--record plays it at about 16x in the background, closes the game and adds the match to the viewer in
~/aoe4-replay-viewer (a copy of github.com/BigManJohn000/aoe4-replay-viewer plus linux/send.py and winpy/).

The game refuses replays from another build, so a copy is relabelled with the installed build. That only works when the
patch didn't change the simulation: the game checks every step, and a replay that drifts is reported here as out of sync.
"""
import argparse, os, re, shutil, struct, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import recfile  # noqa: E402

HOME = Path.home()
APPS = HOME / ".local/share/Steam/steamapps"
GAME = APPS / "common/Age of Empires IV/RelicCardinal.exe"
DOCS = APPS / "compatdata/1466860/pfx/drive_c/users/steamuser/Documents/My Games/Age of Empires IV"
VIEWER = HOME / "aoe4-replay-viewer"
STAGED = f"review_playback_{os.getpid()}.rec"
os.environ.setdefault("DISPLAY", ":1")


def out(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout


def procs():
    """(pid, command line) of everything belonging to a running AoE4: the game, Proton and Steam's wrappers."""
    rows = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            if "RelicCardinal.exe" in cmd and re.match(
                r"(Z:|\S*steam\.exe|\S*reaper|\S*pv-adverb|\S*srt-bwrap|python3 \S*/Steam/"
                r"|/bin/sh -c \S*steam-launch-wrapper)",
                cmd,
            ):
                rows.append((int(d.name), cmd))
    return rows


def close_game():
    """Stop the replay session this script started (its command line names our staged replay), wrappers included."""
    for sig in (15, 15, 9):
        for pid, cmd in procs():
            if STAGED in cmd and (cmd.startswith("Z:") or "steam.exe" in cmd.split(" ")[0] or sig == 9):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        for _ in range(12):
            if not [1 for _p, c in procs() if STAGED in c]:
                return
            time.sleep(1)


def installed_build():
    data = GAME.read_bytes()
    i = data.rfind("FileVersion".encode("utf-16le"))
    return int(re.search(r"\d+\.\d+\.(\d+)\.\d+", data[i : i + 100].decode("utf-16le", "ignore"))[1])


def send(*cmds):
    pid = next(p for p, c in procs() if c.startswith("Z:"))
    env = dict(
        kv.split("=", 1)
        for kv in Path(f"/proc/{pid}/environ").read_bytes().decode(errors="replace").split("\0")
        if "=" in kv
    )
    for k in (
        "WINESERVERSOCKET",
        "WINELOADERNOEXEC",
        "WINEPRELOADRESERVE",
    ):  # private to the game's own process
        env.pop(k, None)
    env["WINEDEBUG"] = "-all"

    def win(p):
        return "Z:" + str(p).replace("/", "\\")

    subprocess.run(
        [env["WINELOADER"], win(VIEWER / "winpy/python.exe"), win(VIEWER / "linux/send.py")],
        # an uncaught script error stops the game, so each line runs protected
        input="\n".join(
            c
            if c in ("toggle", "mouse")
            else f"local f,e=load([===[{c}]===]) if f then f,e=pcall(f) end "
            f'if not f then print("R|LUAERR|"..tostring(e)) end'
            for c in cmds
        ).encode(),
        env=env,
        capture_output=True,
        timeout=60,
    )


def window():
    ids = out("xdotool", "search", "--name", "^Age of Empires IV -dev").split()
    return ids[-1] if ids else None


def wake():
    """Focus the game for a moment, then give focus back. After a monitor change it otherwise stays a small window
    drawing one frame a second, and the simulation advances one step per frame."""
    time.sleep(2)
    win, before = window(), out("xdotool", "getactivewindow").strip()
    if win:
        out("xdotool", "windowactivate", win)
        time.sleep(1.5)
        if before and before != win:
            out("xdotool", "windowactivate", before)


def launch(src, rep, monitor=None):
    """Start the game on this replay. Returns (its script log, the monitor it opened on) once the match is running."""
    if procs():
        sys.exit("Age of Empires IV is already running (or still closing); close it and try again")
    build = installed_build()
    data = bytearray(rep.data)
    struct.pack_into("<H", data, 2, build)
    (DOCS / "playback").mkdir(exist_ok=True)
    with (DOCS / "playback" / STAGED).open("xb") as staged:
        staged.write(data)
    print(
        f"{src.name}: {', '.join(p.name for p in rep.players)}  recorded on {rep.version}, game is {build}",
        flush=True,
    )

    # the game opens on the primary monitor, so the chosen one is primary while the game loads
    mons = re.findall(r"^(\S+) connected (primary)?", out("xrandr"), re.M)
    old = next((m for m, p in mons if p), None)
    want = monitor or next((m for m, p in mons if not p), None)
    switch = want and old and want != old and want in [m for m, _ in mons]
    started, log = time.time(), None
    try:
        if switch:
            out("xrandr", "--output", want, "--primary")
            time.sleep(2)
        subprocess.Popen(
            ["steam", "-applaunch", "1466860", "-dev", "-replay", f"playback:{STAGED}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        while time.time() - started < 180:
            time.sleep(1)
            logs = [p for p in DOCS.glob("LogFiles/AoE4_*/scarlog*") if p.stat().st_mtime > started]
            if logs and "ClassicStart_PostInit" in logs[0].read_text(errors="replace"):
                log = logs[0]
                break
        if not log:
            close_game()
            sys.exit("the replay never loaded")
    finally:
        if switch:
            out("xrandr", "--output", old, "--primary")
    wake()
    print(f"loaded after {time.time() - started:.0f}s", flush=True)
    return log, want or old


def desync(log):
    """Game time in seconds where playback first differed from the replay, or None."""
    warn = next(log.parent.glob("warnings*"), None)
    m = warn and re.search(r"Checksum Error - Frame=(\d+)", warn.read_text(errors="replace"))
    return int(m[1]) / 8 if m else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("replay", nargs="?", type=Path)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--monitor", help="xrandr output to open on (default: the one that isn't primary)")
    a = ap.parse_args()
    src = a.replay or max((HOME / "aoe4-replays").glob("*.rec"), key=lambda p: p.stat().st_mtime)
    rep = recfile.load(src)
    log, _ = launch(src, rep, a.monitor)
    if not a.record:
        (DOCS / "playback" / STAGED).unlink(missing_ok=True)
        time.sleep(15)
        print(
            "playing in sync"
            if desync(log) is None
            else "OUT OF SYNC: a patch changed the game too much for this replay"
        )
        return

    try:
        rec = f"Z:{VIEWER}/recorder/recorder.lua"
        send("toggle")
        for _ in range(4):
            send(
                f'RR_NONCE="r" local f,e=loadfile("{rec}") local ok,x=pcall(f) print("RUN "..tostring(ok)..tostring(e or x))'
            )
            time.sleep(1)
            if "R|READY" in log.read_text(errors="replace"):
                break
        else:
            sys.exit("out of sync" if desync(log) is not None else "the recorder didn't load")
        send("local f=Game_SetSimRate or Misc_SetSimRate f(1000)")
        end, last, moved = rep.duration_seconds - 1.2, -1, time.time()
        while time.time() - moved < 25 and last < end:
            time.sleep(2)
            ts = re.findall(r"R\|T\|([\d.]+)", log.read_text(errors="replace"))
            if ts and float(ts[-1]) != last:
                last, moved = float(ts[-1]), time.time()
        bad = desync(log)
        print(
            f"recorded {last / 60:.1f} of {rep.duration_seconds / 60:.1f} min",
            "" if bad is None else f"OUT OF SYNC from {bad:.0f}s",
        )
        if bad is not None or last < end:
            sys.exit("not added to the viewer")
        rows = [ln.split("R|", 1)[1] for ln in log.read_text(errors="replace").splitlines() if "R|" in ln]
        errors = sum(r.startswith("ERR|") for r in rows)
        rlog = VIEWER / "recordings" / f"{src.stem}.rlog"
        rlog.write_text(f"CAPTURE|errors={errors}|gaps=0\n" + "\n".join(rows) + "\n")
    finally:
        close_game()
        (DOCS / "playback" / STAGED).unlink(missing_ok=True)
    kept = VIEWER / "replays" / src.name
    shutil.copyfile(src, kept)
    r = subprocess.run(
        [sys.executable, "tools/convert.py", str(rlog), str(kept)], cwd=VIEWER, capture_output=True, text=True
    )
    if r.returncode:
        sys.exit(r.stderr[-1500:])
    print(f"open: google-chrome 'file://{VIEWER}/viewer/index.html#{src.stem}'")


if __name__ == "__main__":
    main()
