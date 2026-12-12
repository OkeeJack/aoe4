"""Download the squad's past ranked replays from the official server into ~/aoe4-replays, newest first.

Usage: fetch_replays.py [max games]     Safe to rerun: games already on disk are skipped.
Stops after 10 games in a row that the server no longer has.
"""
import gzip, io, json, os, sys, time, urllib.error, urllib.request, zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "vendor"))
import recfile  # noqa: E402

DEST = Path.home() / "aoe4-replays"
GAMES = (
    "https://aoe4world.com/api/v0/players/{pid}/games?leaderboard=rm_2v2,rm_3v3,rm_4v4&limit=50&page={page}"
)
REPLAY = "https://api.ageofempires.com/api/GameStats/AgeIV/GetMatchReplay/?gameId={gid}&profileId={pid}&matchId={gid}"
PAUSE = 2.0


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "aoe4-replay-tools/1.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(int(wait) if wait.isdigit() else 60)


def unpack(raw):
    if raw[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(raw))
        return z.read(z.namelist()[0])
    return gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10000
    DEST.mkdir(exist_ok=True)
    games = {}
    for p in json.loads((ROOT / "config.json").read_text())["players"]:
        page = 1
        while True:
            rows = json.loads(get(GAMES.format(pid=p["id"], page=page)))["games"]
            for g in rows:
                games.setdefault(g["game_id"], (g["started_at"], p["id"], g["patch"]))
            if len(rows) < 50:
                break
            page += 1
            time.sleep(PAUSE)
    print(f"{len(games)} games listed", flush=True)
    gone = saved = 0
    for gid, (start, pid, patch) in sorted(games.items(), key=lambda x: x[1][0], reverse=True)[:limit]:
        when = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone()
        out = DEST / f"{when:%Y-%m-%d_%H%M}_{gid}.rec"
        if out.exists():
            continue
        time.sleep(PAUSE)
        tmp = out.with_suffix(".part")
        try:
            tmp.write_bytes(unpack(get(REPLAY.format(gid=gid, pid=pid))))
            recfile.load(tmp)
        except urllib.error.HTTPError as e:
            print(f"{out.stem}: HTTP {e.code}", flush=True)
            if e.code == 429:
                sys.exit("rate limited; run again later")
            gone += 1
            if gone >= 10:
                print("10 in a row missing; older ones are gone")
                break
            continue
        except Exception as e:
            print(f"{out.stem}: not usable ({e})", flush=True)
            tmp.unlink(missing_ok=True)
            continue
        os.utime(tmp, (when.timestamp(),) * 2)
        tmp.replace(out)
        gone, saved = 0, saved + 1
        print(f"saved {out.name} (patch {patch})", flush=True)
    print(f"done: {saved} new replays in {DEST}")


if __name__ == "__main__":
    main()
