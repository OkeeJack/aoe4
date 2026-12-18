"""What really happened in a fully recorded game: fights, who lost what, whose army stood idle, raids, floating resources.

Usage: unit_story.py <recording.rlog or game id> [...]     writes ~/aoe4-film/stories/units/<name>.txt and .json

Reads recordings made by play_replay.py --record or record_old_build.py, which hold every unit's position and every kill.
Values are resource costs (food + wood + gold + stone). "Idle" soldiers have had no order in progress for 15+ seconds and
are not near a fight. A fight is a run of soldier or villager deaths close together in time and place.
"""
import collections as C
import json, math, statistics as S, sys
from bisect import bisect_right
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import recfile  # noqa: E402

HOME = Path.home()
RECS = HOME / "aoe4-replay-viewer/recordings"
OUT = HOME / "aoe4-film/stories/units"
NOT_ARMY = ("villager", "scout", "trade", "fishing", "monk", "imam", "prelate", "scholar", "shaman", "priest", "official", "transport", "sheep", "herdable", "cattle", "supervisor")
NEAR, GAP = 45, 12


def clock(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def kind(bp, building):
    if building:
        return "building"
    if "villager" in bp:
        return "villager"
    if not bp.startswith("unit_") or any(w in bp for w in NOT_ARMY):
        return "other"
    return "army"


class Game:
    def __init__(self, path):
        self.name = path.stem
        rep = recfile.load(HOME / "aoe4-replays" / f"{path.stem}.rec")
        names = {1000 + p.pid: (p.name, p.team, p.civ) for p in rep.players}
        self.P, idx = {}, {}
        self.units, self.owner, self.squad = {}, {}, {}
        self.track = C.defaultdict(list)      # unit -> [(t, x, z)]
        self.idle = C.defaultdict(list)       # squad -> [(t, 0/1)]
        self.gone, self.kills, self.bank, self.cost, self.done = {}, [], C.defaultdict(list), {}, []
        self.hits = C.defaultdict(float)
        self.end = 0
        for ln in path.open(errors="replace"):
            f = ln.rstrip("\n").split("|")
            k = f[0]
            if k == "PL":
                idx[f[1]] = int(f[2])
                self.P[int(f[2])] = dict(zip(("name", "team", "civ"), names.get(int(f[2]), (f[2], int(f[4]), f[3]))))
            elif k == "N":
                t = float(f[1])
                for r in f[2].split(";"):
                    v = r.split(",")
                    if len(v) < 9:
                        continue
                    if v[0] not in self.units:
                        self.units[v[0]] = dict(bp=v[2], b=v[4] == "1", born=t)
                        self.squad[v[0]] = v[5]
                    self.owner.setdefault(v[0], []).append((t, idx.get(v[1])))
                    self.track[v[0]].append((t, float(v[6]), float(v[7])))
            elif k == "S":
                t = float(f[1])
                for r in f[2].split(";"):
                    v = r.split(",")
                    if len(v) == 4:
                        self.track[v[0]].append((t, float(v[1]), float(v[2])))
            elif k == "O":
                for r in f[2].split(";"):
                    e, o = r.split(",")
                    self.owner.setdefault(e, []).append((float(f[1]), idx.get(o)))
            elif k == "IS":
                for r in f[2].split(";"):
                    s, v = r.split(",")
                    self.idle[s].append((float(f[1]), v == "1"))
            elif k == "X":
                for e in f[2].split(";"):
                    self.gone.setdefault(e, float(f[1]))
            elif k == "K":
                d = dict(x.split("=", 1) for x in f[2].split(";") if "=" in x)
                num = lambda key, cut: int(d[key][cut:]) if d.get(key, "?")[cut:].isdigit() else None  # noqa: E731
                e = str(num("victim", 1))
                self.gone.setdefault(e, float(f[1]))
                self.kills.append((float(f[1]), e, num("victimOwner", 1), num("killerOwner", 1), str(num("killer", 1))))
            elif k == "B" and len(f) > 4 and f[4]:
                v = sum(float(x.split("=")[1]) for x in f[4].split(",") if x.split("=")[0] in ("food", "wood", "gold", "stone", "merc_byz"))
                # Crews and carts of elephants and siege never die on their own, so the weapon or animal carries the whole cost.
                v = 0 if any(w in f[2] for w in ("siege_cart", "elephant_spearman", "elephant_tower_monk")) else v
                self.cost[idx.get(f[1]), f[2]] = v
                self.cost.setdefault(f[2], v)
            elif k == "P":
                self.bank[idx[f[2]]].append((float(f[1]), sum(map(int, f[3].split(",")))))
            elif k == "T":
                self.end = float(f[1])
        # some deaths don't say whose unit died; use the last recorded owner
        for n, (t, e, vo, ko, killer) in enumerate(self.kills):
            if vo is None and e in self.units and (o := self.own(e, t - 0.2)) in self.P and self.value(e, o):
                self.kills[n] = (t, e, o, ko, killer)
        self.home = {}
        for e, u in self.units.items():
            if "town_center_capital" in u["bp"] and (o := self.own(e, u["born"])) in self.P and o not in self.home:
                self.home[o] = self.track[e][0][1:]
        self.army = [e for e, u in self.units.items() if kind(u["bp"], u["b"]) == "army"]

    def own(self, e, t):
        v = self.owner.get(e, [])
        i = bisect_right(v, (t, 10**9))
        return v[max(0, i - 1)][1] if v else None

    def at(self, e, t):
        v = self.track[e]
        return v[max(0, bisect_right(v, (t, 1e9, 1e9)) - 1)][1:]

    def alive(self, e, t):
        return self.units[e]["born"] <= t < self.gone.get(e, 1e9)

    def value(self, e, o):
        bp = self.units[e]["bp"]
        return self.cost.get((o, bp), self.cost.get(bp, 0))

    def is_idle(self, e, t):
        v = self.idle.get(self.squad[e], [])
        i = bisect_right(v, (t, 2))
        return bool(i) and v[i - 1][1] and t - v[i - 1][0] >= 15

    def place(self, x, z):
        if not self.home:  # nomad starts have no town at first
            return None, "open field"
        o, d = min(((o, math.hypot(x - h[0], z - h[1])) for o, h in self.home.items()), key=lambda r: r[1])
        return (o, "town of") if d < 60 else (o, "near") if d < 110 else (None, "open field")

    def fights(self):
        groups = []
        for t, e, vo, ko, killer in self.kills:
            if e not in self.units or vo not in self.P or ko not in self.P or self.P[vo]["team"] == self.P[ko]["team"]:
                continue
            k = kind(self.units[e]["bp"], self.units[e]["b"])
            if k == "building" and "wall" in self.units[e]["bp"]:
                continue
            x, z = self.at(e, t)
            row = (t, e, vo, ko, x, z, k)
            for g in reversed(groups):
                if t - g[-1][0] > 60:
                    continue
                if any(t - r[0] <= GAP and math.hypot(x - r[4], z - r[5]) < NEAR for r in g[-25:]):
                    g.append(row)
                    break
            else:
                groups.append([row])
        out = []
        for g in groups:
            lost = C.defaultdict(lambda: C.Counter())
            killed = C.Counter()
            for t, e, vo, ko, x, z, k in g:
                v = self.value(e, vo)
                lost[vo][k] += 1
                lost[vo]["value"] += v
                killed[ko] += v
            x, z = S.median(r[4] for r in g), S.median(r[5] for r in g)
            t0, t1 = g[0][0], g[-1][0]
            who, where = self.place(x, z)
            present, away = C.Counter(), C.Counter()
            tm = max(0, t0 - 3)
            for e in self.army:
                if self.alive(e, tm) and (o := self.own(e, tm)) in self.P:
                    ax, az = self.at(e, tm)
                    (present if math.hypot(ax - x, az - z) < 70 else away)[o] += self.value(e, o)
            out.append(dict(t0=t0, t1=t1, x=x, z=z, where=where, whose=who, lost={o: dict(c) for o, c in lost.items()},
                            killed=dict(killed), present=dict(present), away=dict(away),
                            value=sum(c["value"] for c in lost.values())))
        return sorted(out, key=lambda r: r["t0"])

    def timeline(self, step=30, fights=()):
        rows = []
        t = step
        while t < self.end:
            near = [(f["x"], f["z"]) for f in fights if f["t0"] - 15 <= t <= f["t1"] + 10]
            r = {o: dict(army=0.0, idle=0.0, far=[], bank=0) for o in self.P}
            for e in self.army:
                if not self.alive(e, t) or (o := self.own(e, t)) not in self.P:
                    continue
                v = self.value(e, o)
                x, z = self.at(e, t)
                r[o]["army"] += v
                r[o]["idle"] += v if self.is_idle(e, t) and all(math.hypot(x - a, z - b) > 70 for a, b in near) else 0
            for o in r:
                b = self.bank[o]
                i = bisect_right(b, (t, 1e9))
                r[o]["bank"] = b[i - 1][1] if i else 0
                del r[o]["far"]
            rows.append((t, r))
            t += step
        return rows


def report(g):
    F = g.fights()
    T = g.timeline(fights=F)
    nm = {o: p["name"] for o, p in g.P.items()}
    L = [f"{g.name}  {clock(g.end)}  " + " v ".join(", ".join(f"{p['name']} ({p['civ']})" for p in g.P.values() if p["team"] == tm) for tm in sorted({p["team"] for p in g.P.values()}))]
    L.append("\nPLAYERS  army killed / lost (resource value), villagers killed / lost, share of army standing idle, median unspent resources")
    tot = {}
    for o in g.P:
        kv = C.Counter()
        for f in F:
            kv["killed"] += f["killed"].get(o, 0)
            kv["lost"] += f["lost"].get(o, {}).get("value", 0)
            kv["vlost"] += f["lost"].get(o, {}).get("villager", 0)
        kv["vkill"] = sum(1 for t, e, vo, ko, _ in g.kills if ko == o and vo in g.P and g.P[vo]["team"] != g.P[o]["team"] and e in g.units and "villager" in g.units[e]["bp"])
        late = [r[o] for t, r in T if t >= 360]
        a = sum(x["army"] for x in late)
        kv["idle"] = round(sum(x["idle"] for x in late) / a, 3) if a else None
        kv["bank"] = S.median(x["bank"] for x in late) if late else 0
        tot[o] = dict(kv)
        L.append(f"  {nm[o]:<18} {kv['killed']:>7.0f} / {kv['lost']:<7.0f} {kv['vkill']:>3} / {kv['vlost']:<3}  idle {kv['idle'] if kv['idle'] is not None else 0:.0%}   unspent {kv['bank']:.0f}")
    L.append("\nARMY VALUE (idle share) and unspent, every 2 minutes")
    for t, r in T:
        if t % 120 == 0:
            L.append(f"  {clock(t):>5}  " + "  |  ".join(f"{nm[o][:10]:<10} {v['army']:>6.0f} ({v['idle'] / v['army'] if v['army'] else 0:>4.0%}) +{v['bank']:<5}" for o, v in r.items()))
    L.append("\nFIGHTS worth 400+ resources, or 3+ villagers")
    for f in F:
        if f["value"] < 400 and sum(c.get("villager", 0) for c in f["lost"].values()) < 3:
            continue
        L.append(f"  {clock(f['t0'])}-{clock(f['t1'])}  {f['where']} {nm.get(f['whose'], '')}".rstrip())
        for o in g.P:
            c = f["lost"].get(o, {})
            if f["present"].get(o, 0) + f["away"].get(o, 0) + c.get("value", 0) == 0:
                continue
            L.append(f"      {nm[o]:<18} army there {f['present'].get(o, 0):>6.0f}, elsewhere {f['away'].get(o, 0):>6.0f}; lost {c.get('value', 0):>6.0f}" + "".join(f", {c[k]} {w}" for k, w in (("army", "soldiers"), ("villager", "villagers"), ("building", "buildings")) if c.get(k)) + f"; killed {f['killed'].get(o, 0):.0f}")
    return "\n".join(L) + "\n", dict(players={str(o): {**p, **tot[o]} for o, p in g.P.items()}, fights=F, timeline=T, end=g.end)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for a in sys.argv[1:] or sys.exit(__doc__):
        p = Path(a) if Path(a).exists() else next(RECS.glob(f"*{a}.rlog"), None)
        if not p:
            print("no recording for", a)
            continue
        txt, data = report(Game(p))
        (OUT / f"{p.stem}.txt").write_text(txt)
        (OUT / f"{p.stem}.json").write_text(json.dumps(data))
        print(txt)


if __name__ == "__main__":
    main()
