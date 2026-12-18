"""Odd stats for Wrapped from full recordings: wrapped_odd.py [year]   writes ~/aoe4-wrapped/data/<year>_odd.json

Wololos (units and villagers that changed sides), sheep passed between teammates, scouts killed by town centers, villagers killed
by wolves and boars, relics picked up, sacred sites taken, keeps, walls, wonders, and idle time up to 15:00.
A relic counts for the monk next to it when it first moves or leaves the ground. Wall length adds up the distance between neighboring finished pieces (the game's grid is 4 per tile).
Only ranked games with a recording count; "games" says how many that is for each player.
"""
import collections as C
import json, math, statistics, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unit_story as us  # noqa: E402

OUT = Path.home() / "aoe4-wrapped/data"


HOLY = ("monk", "prelate", "imam", "shaman", "priest", "dervish", "volva", "scholar")
EARLY = 900


def extras(g, path, out, who):
    """The stats that need records unit_story.Game doesn't keep."""
    kind, pos, gone, built, queue = {}, C.defaultdict(list), {}, set(), C.defaultdict(list)
    for ln in path.open(errors="replace"):
        f = ln.rstrip("\n").split("|")
        if f[0] in ("GN", "GS"):
            for r in f[2].split(";"):
                v = r.split(",")
                if f[0] == "GN" and len(v) > 3 and (v[1].startswith("relic") or "wolf" in v[1] or "boar" in v[1]):
                    kind[v[0]] = v[1]
                    pos[v[0]].append((float(f[1]), float(v[2]), float(v[3])))
                elif f[0] == "GS" and v[0] in kind and len(v) > 2:
                    pos[v[0]].append((float(f[1]), float(v[1]), float(v[2])))
        elif f[0] == "GX":
            for e in f[2].split(";"):
                if e in kind:
                    gone[e] = float(f[1])
        elif f[0] == "C":
            built.add(next(x[8:] for x in f[2].split(";") if x.startswith("entity=e")))
        elif f[0] == "PQ":
            for r in f[2].split(";"):
                v = r.split(",")
                queue[v[0]].append((float(f[1]), int(v[1])))
    dist = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])  # noqa: E731
    for t, e, vo, _, killer in g.kills:
        if vo in who and e in g.units and "villager" in g.units[e]["bp"] and not kind.get(killer, "relic").startswith("relic"):
            out[who[vo]]["wolves" if "wolf" in kind[killer] else "boars"] += 1
    for e, n in kind.items():
        if n != "relic":
            continue
        home = pos[e][0][1:]
        moved = next((r for r in pos[e] if dist(r[1:], home) > 3), None)
        if moved:  # carried: whoever walks with it
            t, at = moved[0], moved[1:]
        elif e in gone:  # put away before it was seen moving
            t, at = gone[e], home
        else:
            continue
        d = [(dist(g.at(u, s), at), g.own(u, s)) for u, v in g.units.items() if any(h in v["bp"] for h in HOLY) and not v["b"]
             for s in range(int(t) - 10, int(t) + 1, 2) if g.alive(u, s)]  # things on the map are read every 10 seconds
        if d and min(d)[0] < 6 and min(d)[1] in who:
            out[who[min(d)[1]]]["relics"] += 1
    walls = C.defaultdict(list)
    for e, u in g.units.items():
        bp, o = u["bp"], g.own(e, u["born"] + 1)
        if bp.startswith("holy_site"):
            prev = None
            for _, o2 in g.owner[e]:
                if o2 != prev and o2 in who:
                    out[who[o2]]["sites"] += 1
                prev = o2
        if o not in who or not u["b"]:
            continue
        if e in built:
            out[who[o]]["keeps"] += "defense_keep" in bp
            out[who[o]]["wonders"] += "wonder" in bp and "_age" not in bp  # building_wonder_ageN_* are Mongol landmarks
            if "palisade" in bp or "defense_wall" in bp:
                walls[o, "wood" if "palisade" in bp else "stone"].append(g.track[e][0][1:])
    for (o, what), pts in walls.items():
        pts = list(dict.fromkeys(pts))
        out[who[o]][what] += sum(min([5.7] + [dist(a, b) for b in pts if b is not a]) for a in pts) if len(pts) > 1 else 4 * len(pts)
    end = min(g.end, EARLY)
    for o, n in who.items():
        idle = work = 0
        for e, u in g.units.items():
            if "villager" not in u["bp"] or u["born"] >= end or g.own(e, u["born"]) != o:
                continue
            a, z, since = u["born"], min(end, g.gone.get(e, 1e9)), None
            work += z - a
            for t, lazy in [*g.idle.get(g.squad[e], []), (z, False)]:
                if lazy and since is None:
                    since = max(t, a)
                elif not lazy and since is not None:
                    idle += max(0, min(t, z) - since)
                    since = None
        tc = next((e for e, u in g.units.items() if "town_center_capital" in u["bp"] and g.own(e, u["born"]) == o), None)
        if tc and queue[tc] and end == EARLY and g.gone.get(tc, 1e9) >= EARLY:
            v = [*queue[tc], (end, 0)]
            out[n]["tcIdle"].append(sum(max(0, min(b, end) - a) for (a, q), (b, _) in zip(v, v[1:]) if not q))
            out[n]["vilIdle"].append(idle / 60)


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    people = json.loads((OUT / f"{year}_wrapped.json").read_text())["people"]
    names = [p["name"] for p in people]
    maps = {}
    for n in names:
        f = OUT / f"{year}_{n}.json"
        for g in json.loads(f.read_text()) if f.exists() else []:
            maps[str(g["game_id"])] = g["map"]
    new = lambda: dict(games=0, scouts=0, tc=0, first=None, sheepIn=C.Counter(), sheepOut=C.Counter(), wololo=0, wololoed=0, casts=0, best=None, worst=None, wolves=0, boars=0, relics=0, sites=0, keeps=0, wonders=0, wood=0, stone=0, tcIdle=[], vilIdle=[])  # noqa: E731
    out = {n: new() for n in names + ["opponents"]}
    for f in sorted(us.RECS.glob(f"{year}*.rlog")):
        gid = f.stem.split("_")[-1]
        if gid not in maps:
            continue
        g = us.Game(f)
        who = {o: p["name"] if p["name"] in names else "opponents" for o, p in g.P.items()}
        team = {p["team"] for p in g.P.values() if p["name"] in names}
        who = {o: w for o, w in who.items() if w != "opponents" or g.P[o]["team"] not in team}  # leave guests and strangers on our side out
        for w in who.values():
            out[w]["games"] += 1
        for t, e, vo, ko, killer in g.kills:
            if vo in who and ko != vo and e in g.units and g.units[e]["bp"].startswith("unit_scout"):
                r = out[who[vo]]
                r["scouts"] += 1
                if "town_center" in g.units.get(killer, {}).get("bp", ""):
                    r["tc"] += 1
                    if not r["first"] or t < r["first"][0]:
                        r["first"] = [round(t), gid, maps[gid]]
        extras(g, f, out, who)
        turned = C.Counter()
        for e, v in g.owner.items():
            for (_, a), (t, b) in zip(v, v[1:]):
                if a == b or a not in g.P or b not in g.P or e not in g.units:
                    continue
                bp, ally = g.units[e]["bp"], g.P[a]["team"] == g.P[b]["team"]
                if "herdable" in bp and ally and who.get(a, "opponents") != "opponents" and who.get(b, "opponents") != "opponents":
                    out[who[b]]["sheepIn"][who[a]] += 1
                    out[who[a]]["sheepOut"][who[b]] += 1
                elif bp.startswith("unit_") and not ally and us.kind(bp, False) in ("army", "villager"):
                    turned[b, a, int(t // 10)] += 1
        for total, peak, side in (("wololo", "best", 0), ("wololoed", "worst", 1)):  # one cast can take units from two players
            casts = C.defaultdict(list)
            for k, n in turned.items():
                casts[k[side], k[2]].append((n, g.P[k[1 - side]]["name"]))
            for (o, t), v in casts.items():
                if o in who and who[o] != "opponents":
                    r, n = out[who[o]], sum(x[0] for x in v)
                    r[total] += n
                    r["casts"] += side == 0
                    if not r[peak] or n > r[peak][0]:
                        r[peak] = [n, t * 10, gid, maps[gid], max(v)[1]]
    for r in out.values():
        for k in ("tcIdle", "vilIdle"):
            r[k] = round(statistics.median(r[k]), 1) if r[k] else None
        r["wood"], r["stone"] = round(r["wood"]), round(r["stone"])
    (OUT / f"{year}_odd.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    for n, r in out.items():
        print(n, {k: dict(v) if isinstance(v, C.Counter) else v for k, v in r.items()})


if __name__ == "__main__":
    main()
