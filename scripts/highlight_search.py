"""Rank replay windows for manual review, using only the local match archive."""
from collections import Counter
from pathlib import Path
import json, math, statistics

ROOT = Path(__file__).resolve().parents[1]
REPLAYS = Path.home() / "aoe4-replays"
OUT = Path.home() / "aoe4-film/legends"
MET = json.loads((ROOT / "data/game_metrics.json").read_text())


def roster(path):
    data = json.loads(path.read_text())
    return {p["name"]: str(p["id"]) for p in data.get("players", data.get("people", []))}


def read(path):
    return json.JSONDecoder().raw_decode(path.read_text().split("const D=", 1)[1])[0]


def search(config=ROOT / "config.json"):
    PEOPLE = roster(config)
    picks = {n: [] for n in PEOPLE}
    seen = set()
    for path in sorted(REPLAYS.glob("*_*_*.html")):
        gid = path.stem.split("_")[-1]
        if not gid.isdigit() or gid in seen:
            continue
        seen.add(gid)
        d = read(path)
        stats = MET.get(gid, {}).get("p", {})
        players = d["players"]
        for i, p in enumerate(players):
            name = p["name"]
            if name not in PEOPLE:
                continue
            me = stats.get(PEOPLE[name], {})
            own = [r for r in d["moves"] if r[1] == i and r[4]]
            if not own:
                continue

            def add(kind, s, t, x, z, **other):
                picks[name].append(
                    dict(
                        game=gid,
                        date=path.stem[:10],
                        map=d["map"],
                        kind=kind,
                        score=round(s, 2),
                        t=t,
                        x=x,
                        z=z,
                        result=me.get("res"),
                        **other
                    )
                )

            # Search each player's busiest distinct 45-second engagement near a single point.
            clusters = Counter((int(t // 45), round(x / 60), round(z / 60)) for t, _, x, z, _ in own)
            (bucket, xx, zz), count = clusters.most_common(1)[0]
            if me.get("m"):
                kd, vl, kills = me["m"][14:17]
                if kills and kills >= 20:
                    for k, v in [("kd", kd), ("kills", kills)]:
                        if v:
                            add(k, v, bucket * 45, xx * 60, zz * 60, kills=kills, kd=kd, orders=count)
            for j, victim in enumerate(players):
                if victim["ours"] == p["ours"]:
                    continue
                buildings = [(x, z) for t, k, x, z, b, _ in d["builds"] if k == j and t < 420 and b != "Wall"]
                if len(buildings) < 2:
                    continue
                bx, bz = map(statistics.median, zip(*buildings))
                civ = victim["civ"].lower().replace(" ", "_")
                opts = [a for a in stats.values() if a["civ"] == civ and a["team"] != me.get("team")]
                if len(opts) != 1 or not me:
                    continue
                for m, deaths in enumerate(opts[0].get("vd") or []):
                    if deaths < 5 or m * 60 + 115 > d["dur"]:
                        continue
                    nearby = [
                        (t, k, x, z)
                        for t, k, x, z, a in d["moves"]
                        if a
                        and m * 60 - 12 <= t < (m + 1) * 60
                        and math.hypot(x - bx, z - bz) < 76
                        and players[k]["ours"] == p["ours"]
                    ]
                    hits = [r for r in nearby if r[1] == i]
                    if len(hits) < 4:
                        continue
                    share = len(hits) / len(nearby)
                    if share < 0.55:
                        continue
                    x, z = map(statistics.median, zip(*(r[2:] for r in hits)))
                    add(
                        "raid",
                        deaths * share * min(1, len(hits) / 10),
                        m * 60,
                        x,
                        z,
                        victim=victim["name"],
                        deaths=deaths,
                        own=len(hits),
                        team=len(nearby),
                        first=hits[0][0],
                        last=hits[-1][0],
                    )
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / "candidates.json").write_text(json.dumps(picks, indent=1))
    print(len(seen), "unique dated IDs")
    for n, rows in picks.items():
        print(n)
        for k in ("raid", "kd", "kills"):
            top = sorted((r for r in rows if r["kind"] == k), key=lambda r: -r["score"])[:5]
            print(k, [(r["game"], r["score"], r["t"], r["result"]) for r in top])


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--roster", type=Path, default=ROOT / "config.json")
    search(parser.parse_args().roster)
