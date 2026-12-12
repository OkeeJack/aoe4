"""Count what each squad player did in each saved replay of one year.

Usage: wrapped_replays.py [year]   writes ~/aoe4-wrapped/data/<year>_replays.json: {game id: {player: counts}}
"""
import json, math, re, sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import recfile

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "aoe4-wrapped/data"
NAMES = json.loads((ROOT / "scripts/vendor/names.json").read_text())
PASSIVE = {0x8B, 0x8F, 0x92, 0x94, 0x99, 0x9A}  # bookkeeping the game writes by itself


def one(path):
    rep = recfile.load(path)
    who = {p.pid: p.name for p in rep.players}
    out = {
        n: {
            "orders": 0,
            "kinds": Counter(),
            "train": Counter(),
            "build": Counter(),
            "research": Counter(),
            "cam": 0.0,
            "first": {},
            "minutes": Counter(),
        }
        for n in who.values()
    }
    for tick, pid, typ, *_ in rep.orders():
        if pid in who and typ not in PASSIVE:
            o = out[who[pid]]
            o["orders"] += 1
            o["kinds"][recfile.COMMAND_NAMES.get(typ, hex(typ))] += 1
            o["minutes"][tick // 480] += 1
            o["last"] = tick / 8
    for c in rep.commands():
        if c.pid in who:
            name = (NAMES.get(str(c.pbgid)) or [0, "Wall" if c.kind == "build" else "Unknown"])[1]
            o = out[who[c.pid]]
            o[c.kind][name] += 1
            o["first"].setdefault(f"{c.kind}:{name}", round(c.time))
    at = {}
    for c in rep.cameras():
        if c.pid in who:
            x, _, z = c.eye
            if c.pid in at:
                out[who[c.pid]]["cam"] += math.dist(at[c.pid], (x, z))
            at[c.pid] = (x, z)
    # resources sent to teammates: "food,wood,gold,stone,n|..." where n counts players by id, from 1
    order, gifts = [p.name for p in sorted(rep.players, key=lambda p: p.pid)], []
    for t in rep.ticks():
        for _, payload in t.blocks:
            for c in recfile.block_commands(payload):
                m = re.search(rb"(?:\d+,\d+,\d+,\d+,\d+\|)+", c) if len(c) > 40 and c[2] == 0x8F else None
                for row in m[0].decode().split("|")[:-1] if m else []:
                    *v, to = map(int, row.split(","))
                    if sum(v) and c[3] & 0x7F in who:
                        gifts.append([round(t.tick / 8), who[c[3] & 0x7F], order[to - 1], v])
    chats = [[round(c.tick / 8), c.sender, c.message] for c in rep.chats]
    return path.stem.split("_")[-1], {
        "file": path.name,
        "dur": rep.duration_seconds,
        "players": out,
        "chat": chats,
        "gifts": gifts,
    }


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    files = sorted((Path.home() / "aoe4-replays").glob(f"{year}-*_*_*.rec"))
    with ProcessPoolExecutor(8) as ex:
        res = dict(ex.map(one, files))
    (OUT / f"{year}_replays.json").write_text(json.dumps(res))
    print(len(res), "replays")


if __name__ == "__main__":
    main()
