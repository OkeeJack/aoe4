"""Collect what each regular typed in their ranked games of one year.

Usage: wrapped_chat.py [year] [max downloads]   writes ~/aoe4-wrapped/data/<year>_chat.json: {game id: {player: [[second, text], ...]}}

A replay holds only the chat of the player whose copy it is, so every regular's own copy is downloaded, read and
thrown away. Safe to rerun: copies already read are skipped. One request every two seconds.
"""
import gzip, io, json, sys, tempfile, time, urllib.error, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "vendor"))
import recfile  # noqa: E402

D = Path.home() / "aoe4-wrapped/data"
URL = "https://api.ageofempires.com/api/GameStats/AgeIV/GetMatchReplay/?gameId={gid}&profileId={pid}&matchId={gid}"


def lines(path, name):
    rep = recfile.load(path)
    for _ in rep.ticks():
        pass
    out = []
    for c in rep.chats:  # each line is stored twice, a second or two apart
        t = round(c.tick / 8)
        if not any(x == c.message and t - s <= 3 for s, x, _ in out):
            out.append([t, c.message, c.sender])
    return out


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10000
    people = [(p["id"], p["name"]) for p in json.loads((D / f"{year}_wrapped.json").read_text())["people"]]
    games = {}
    for p in json.loads((ROOT / "config.json").read_text())["players"]:
        games.update({g["game_id"]: g for g in json.loads((D / f"{year}_{p['name']}.json").read_text())})
    dst = D / f"{year}_chat.json"
    chat = json.loads(dst.read_text()) if dst.exists() else {}
    n = 0
    for gid, g in sorted(games.items(), key=lambda x: x[1]["started_at"], reverse=True):
        here = {x["player"]["profile_id"] for t in g["teams"] for x in t}
        for pid, name in people:
            if pid not in here or name in chat.get(str(gid), {}) or n >= limit:
                continue
            n += 1
            time.sleep(2)
            try:
                req = urllib.request.Request(
                    URL.format(gid=gid, pid=pid), headers={"User-Agent": "aoe4-replay-tools/1.0"}
                )
                raw = urllib.request.urlopen(req, timeout=90).read()
                if raw[:2] == b"PK":
                    z = zipfile.ZipFile(io.BytesIO(raw))
                    raw = z.read(z.namelist()[0])
                elif raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                with tempfile.NamedTemporaryFile(suffix=".rec") as f:
                    f.write(raw)
                    f.flush()
                    got = lines(Path(f.name), name)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    dst.write_text(json.dumps(chat))
                    sys.exit("rate limited; run again later")
                got = None  # the server has no copy for this player
            except Exception as e:
                print(gid, name, "not usable:", e, flush=True)
                got = None
            chat.setdefault(str(gid), {})[name] = got
            if got:
                print(gid, name, got, flush=True)
            if n % 10 == 0:
                dst.write_text(json.dumps(chat))
    dst.write_text(json.dumps(chat))
    print(f"done: {n} copies, {sum(v is None for c in chat.values() for v in c.values())} missing")


if __name__ == "__main__":
    main()
