"""Film moments of a replay in Age of Empires IV: one game launch, one mp4 per shot.

Usage: film_replay.py replay.rec shots.json out_folder

shots.json: [{"id": "01-raid", "t0": 650, "t1": 690, "x": -83, "z": 118, "speed": 1.0, "ui": true}, ...]
  t0/t1 game seconds; x/z map position (or "path": [[t, x, z], ...] to move the camera); zoom = 0 (furthest, the default) to 1 (close);
  speed = game speed while filming (2 fits a minute of fighting in 30 s); ui = keep the game's interface (default true).

The game is filmed from the screen, so leave its window uncovered. Your game settings are put back afterwards.
"""
import math
import json, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

import play_replay as pr
import recfile

CONFIG = pr.DOCS / "configuration_system.lua"
SAVED = pr.DOCS / "configuration_system.before-filming.lua"
W, H = 1920, 1080
FILMING = {
    "windowmode": "0",
    "resolution": f'"{W}:{H}:0:0"',
    "antialiasing": "2.00000",
    "verticalsync": "false",
}
TICKS = 8  # simulation steps per second at normal speed


def film_settings():

    shutil.copy2(CONFIG, SAVED)
    text = CONFIG.read_text()
    for k, v in FILMING.items():
        text, n = re.subn(rf'(setting = "{k}",\s*\n\s*variant\w+ = )[^,\r\n]+', lambda m: m[1] + v, text)
        assert n == 1, k
    CONFIG.write_text(text)


def restore_settings():
    if SAVED.exists():
        SAVED.replace(CONFIG)


class Film:
    def __init__(self, log):
        self.log, self.seq = log, 0
        self.cmd = pr.VIEWER / "linux/film_cmd.lua"
        self.cmd.unlink(missing_ok=True)
        pr.send("toggle")
        time.sleep(2)  # text typed while the console opens is lost
        n = len(self.text())
        pr.send(
            f'FM_DIR="Z:{pr.VIEWER}/linux/" assert(loadfile("Z:{Path(__file__).resolve().with_suffix(".lua")}"))()'
        )
        self.wait("R|FILM|READY", n, 15)
        pr.send("toggle")

    def text(self):
        return self.log.read_text(errors="replace")

    def run(self, code, expect=None, timeout=15):
        """Run Lua in the game through the command file; wait for `expect` in the log (default: that it ran)."""
        self.seq += 1
        n, tmp = len(self.text()), self.cmd.with_suffix(".tmp")
        tmp.write_text(
            f'if FM_SEQ < {self.seq} then FM_SEQ = {self.seq} {code} print("R|FILM|DID|{self.seq}|") end\n'
        )
        tmp.replace(self.cmd)
        return self.wait(expect or f"R|FILM|DID|{self.seq}|", n, timeout)

    def wait(self, expect, start, timeout):
        """`timeout` is seconds without a replay heartbeat: the game sometimes locks up for good."""
        end, seen = time.time() + timeout, 0
        while time.time() < end:
            t = self.text()[start:]
            beats = t.count("R|FILM|BEAT|")
            if beats > seen:
                end, seen = time.time() + timeout, beats
            if "R|LUAERR" in t or "R|FILM|ERR" in t:
                raise RuntimeError(re.search(r"R\|(?:LUAERR|FILM\|ERR).*", t)[0])
            if expect in t:
                return t
            time.sleep(0.1)
        raise TimeoutError(expect)

    def rect(self):
        g = pr.out("xwininfo", "-id", pr.window())
        n = lambda k: int(re.search(k + r":\s+(-?\d+)", g)[1])
        return n("Absolute upper-left X"), n("Absolute upper-left Y"), n("Width"), n("Height")

    def shoot(self, s, dst):
        print("seeking", s["id"], flush=True)
        path = s.get("path") or [[s["t0"], s["x"], s["z"]]]
        lua = ",".join("{%.1f,%.1f,%.1f}" % tuple(p) for p in path)
        # Center once before seeking. Lua holds the view during capture.
        pr.send("mouse")
        self.run(
            f'FM_ID="{s["id"]}" FM_END={s["t1"]} FM_T={s["t0"]} FM_PATH={{{lua}}} FM_ZOOM={s.get("zoom", 0)} '
            f'FM_RATE={TICKS * s.get("speed", 1)} FM_UI={"true" if s.get("ui", True) else "false"} FM_Go()',
            f'R|FILM|AT|{s["id"]}|',
            30,
        )
        x, y, w, h = self.rect()
        secs = (s["t1"] - s["t0"]) / s.get("speed", 1)
        start = len(self.text())
        rec = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "x11grab",
                "-draw_mouse",
                "0",
                "-framerate",
                "30",
                "-video_size",
                f"{w // 2 * 2}x{h // 2 * 2}",
                "-i",
                f"{os.environ.get('DISPLAY', ':1')}+{x},{y}",
                "-t",
                f"{secs+10:.1f}",
                "-vf",
                f"scale={W}:{H}",
                "-c:v",
                "h264_nvenc",
                "-preset",
                "slow",
                "-cq",
                "23",
                "-b:v",
                "0",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(dst),
            ]
        )
        marker = f'R|FILM|END|{s["id"]}|'
        try:
            while rec.poll() is None:
                if marker in self.text()[start:]:
                    break
                time.sleep(0.05)
            else:
                if rec.returncode:
                    raise RuntimeError("recording failed")
                raise TimeoutError(marker)
        finally:
            if rec.poll() is None:
                rec.send_signal(signal.SIGINT)
                rec.wait(timeout=15)
        if rec.returncode not in (0, 255):
            raise RuntimeError("recording failed")
        self.run("")  # times out if the game froze while filming


def usable(path, shot):
    """Reject incomplete files, including MP4s without a finalized video stream."""
    if not path.is_file():
        return False
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        return False
    expected = (shot["t1"] - shot["t0"]) / shot.get("speed", 1)
    try:
        stream = json.loads(result.stdout)["streams"][0]
        return (stream["width"], stream["height"]) == (W, H) and max(0.1, expected - 1) <= float(
            stream["duration"]
        ) <= expected + 10
    except (KeyError, IndexError, ValueError):
        return False


def validate(shots):
    def number(n):
        return type(n) in (int, float) and math.isfinite(n)

    seen = set()
    if not isinstance(shots, list) or not shots:
        raise ValueError("Expected a nonempty shot list")
    for s in shots:
        name = s["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in seen:
            raise ValueError(f"Invalid or repeated shot ID {name!r}")
        seen.add(name)
        a, b, rate, zoom = s["t0"], s["t1"], s.get("speed", 1), s.get("zoom", 0)
        if not all(map(number, (a, b, rate, zoom))) or not (0 <= a < b and rate > 0 and 0 <= zoom <= 1):
            raise ValueError(f"Invalid time, speed or zoom for {name}")
        path = s.get("path") or [[a, s["x"], s["z"]]]
        if any(len(point) != 3 or not all(map(number, point)) for point in path):
            raise ValueError(f"Invalid camera coordinates for {name}")
        if any(x[0] >= y[0] for x, y in zip(path, path[1:])):
            raise ValueError(f"Camera times must increase for {name}")


def main():
    src, shots, dst = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    validate(shots)
    dst.mkdir(parents=True, exist_ok=True)
    signal.signal(
        signal.SIGTERM, lambda *_: sys.exit(1)
    )  # so a killed run still closes the game and restores settings
    if pr.procs():
        sys.exit("Age of Empires IV is already running; close it and try again")
    for attempt in range(6):
        todo = sorted((s for s in shots if not usable(dst / f"{s['id']}.mp4", s)), key=lambda s: s["t0"])
        if not todo:
            return print("every shot is filmed")
        if attempt == 5:
            break
        try:
            film_all(src, todo, dst)
        except (TimeoutError, subprocess.TimeoutExpired):
            print("the game froze; starting it again", flush=True)
    sys.exit("gave up after 5 launches")


def film_all(src, shots, dst):
    if SAVED.exists():
        raise RuntimeError(f"Review and restore the previous settings backup first: {SAVED}")
    if (pr.DOCS / "playback" / pr.STAGED).exists():
        raise RuntimeError(f"Move the existing {pr.STAGED} before filming")
    try:
        film_settings()
        log, _ = pr.launch(src, recfile.load(src))
        film, last, tmp = Film(log), -3, dst / "filming.tmp.mp4"
        for s in shots:
            if s["t0"] - 3 < last:
                continue  # overlaps the shot before it: filmed on the next launch
            film.shoot(s, tmp)
            if pr.desync(log) is not None:
                sys.exit("playback went out of sync: this replay's patch is too old to film")
            if not usable(tmp, s):
                raise RuntimeError(f"invalid recording for {s['id']}: {tmp}")
            final = dst / f"{s['id']}.mp4"
            if final.exists():
                final.rename(final.with_suffix(f".{time.time_ns()}.bak"))
            tmp.rename(final)
            last = s["t1"]
            print(f"filmed {s['id']}", flush=True)
    finally:
        try:
            pr.close_game()
        finally:
            restore_settings()
            (pr.DOCS / "playback" / pr.STAGED).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
