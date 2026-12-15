"""Find actionable, MMR-controlled win trends for each squad player.

Usage: python scripts/trends.py            (reads data/*.json, prints a report; --json also writes data/trends.json)

Every finding is controlled for the team MMR gap where the gap is known (data/game_features.csv),
and reported with n, win rates either side of a data-chosen threshold, and an MMR-adjusted odds ratio.
"""
import csv, json, math, os, sys
from collections import defaultdict
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
J = lambda f: json.load(open(os.path.join(ROOT, "data", f)))
cfg = json.load(open(os.path.join(ROOT, "config.json")))
NAME = {str(p["id"]): p["name"] for p in cfg["players"]}
cache, details, analysis = J("game_metrics.json"), J("details.json"), J("analysis.json")
KEYS = details["keys"]; IX = {k: i for i, k in enumerate(KEYS)}
gap = {}
for r in csv.DictReader(open(os.path.join(ROOT, "data", "game_features.csv"))):
    if r["mmr_gap"] not in ("", "None"):
        gap[r["id"]] = float(r["mmr_gap"])
MIN_SIDE = 25


def med(v):
    v = [x for x in v if x is not None]
    return float(np.median(v)) if v else None


# ---------------------------------------------------------------- one row per (game, squad player)
rows = []
for gid, g in cache.items():
    if "p" not in g:
        continue
    ps = g["p"]
    sq = [pid for pid in ps if pid in NAME]
    if not sq:
        continue
    team = ps[sq[0]].get("team")
    mine = [p for p in ps.values() if p.get("team") == team]
    opp = [p for p in ps.values() if p.get("team") != team]
    res = ps[sq[0]].get("res")
    if res not in ("win", "loss") or not opp:
        continue
    for pid in sq:
        me = ps[pid]; m = me["m"]
        f = {k: m[IX[k]] for k in KEYS}
        om = {k: med([o["m"][IX[k]] for o in opp]) for k in KEYS}
        for k in ("feudal", "castle", "v5", "v10", "v15", "r10", "r15", "m10", "m15", "apm"):
            f["d_" + k] = None if f[k] is None or om[k] is None else f[k] - om[k]
        vd = me.get("vd")
        f["vl10"] = sum(vd[:10]) if vd else None
        f["vl15"] = sum(vd[:15]) if vd else None
        cv = me.get("cv") or []
        f["v8"] = cv[8] if len(cv) > 8 else None
        bo = me.get("bo") or {}
        bd = bo.get("bd") or {}
        # extra Town Centers: older summaries log the starting one (time 0) under town_center, newer ones as town_centre_capitol
        tcs = [x for k2, x in bd.items() if k2 in ("town_center", "town_centre_capitol")]
        nby15 = sum(x[4] for x in tcs) - (1 if any(x[3] == 0 for x in tcs) else 0)
        ts = sorted(t for x in tcs for t in (x[3], x[5]) if t)
        f["tc2"] = None if not bd else int(nby15 >= 1)
        f["tc2_t"] = ts[0] if ts else None
        mil = [u[4] for u in (bo.get("u") or {}).values() if u[4] is not None]
        f["first_mil"] = min(mil) if mil else None
        f["army10"] = sum(u[1] for u in (bo.get("u") or {}).values()) if bo.get("u") is not None else None
        for b, key in (("stable", "stable_t"), ("archery_range", "range_t"), ("barracks", "barracks_t"), ("blacksmith", "smith_t")):
            x = bd.get(b)
            f[key] = x[3] if x and x[3] is not None else None
        rows.append({"id": gid, "name": NAME[pid], "civ": me.get("civ"), "win": 1 if res == "win" else 0,
                     "size": len(mine), "gap": gap.get(gid), "f": f})
rows.sort(key=lambda r: int(r["id"]))

# ---------------------------------------------------------------- stats helpers
def logit(X, y, iters=50, ridge=1e-3):
    X = np.column_stack([np.ones(len(y)), X]); w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w)); W = p * (1 - p)
        H = X.T @ (X * W[:, None]) + ridge * np.eye(len(w)); g = X.T @ (y - p) - ridge * w
        step = np.linalg.solve(H, g); w += step
        if np.abs(step).max() < 1e-8:
            break
    se = np.sqrt(np.diag(np.linalg.inv(H)))
    return w, se


def evaluate(sub, k, d):
    """d=+1 higher is better, -1 lower is better. Returns MMR-adjusted OR per 1 SD and best threshold."""
    xs = [(r["f"].get(k), r["win"], r["gap"]) for r in sub if r["f"].get(k) is not None]
    if len(xs) < 2 * MIN_SIDE:
        return None
    x = np.array([a for a, _, _ in xs], float); y = np.array([b for _, b, _ in xs], float)
    if x.std() == 0:
        return None
    out = {"k": k, "n": len(xs), "win_med": med([a for a, b, _ in xs if b]), "loss_med": med([a for a, b, _ in xs if not b]),
           "now": med([a for a, _, _ in xs[-30:]]), "before": med([a for a, _, _ in xs[:-30]])}
    gx = [(a, b, c) for a, b, c in xs if c is not None]
    if len(gx) >= 2 * MIN_SIDE:
        xa = np.array([a for a, _, _ in gx], float); ya = np.array([b for _, b, _ in gx], float); ga = np.array([c for _, _, c in gx], float)
        sd = xa.std() or 1
        w, se = logit(np.column_stack([(ga - ga.mean()) / (ga.std() or 1), (xa - xa.mean()) / sd]), ya)
        b = w[2] * d
        out.update({"nG": len(gx), "or": math.exp(b), "lo": math.exp(b - 1.96 * se[2]), "hi": math.exp(b + 1.96 * se[2]), "sd": sd})
    # threshold between the 25th and 75th percentile with the biggest win-rate split, both sides >= MIN_SIDE
    best = None
    for q in range(25, 76, 5):
        t = float(np.percentile(x, q))
        good = (x >= t) if d > 0 else (x <= t)
        if good.sum() < MIN_SIDE or (~good).sum() < MIN_SIDE:
            continue
        a, bb = y[good].mean(), y[~good].mean()
        if best is None or a - bb > best[1] - best[2]:
            best = (t, a, bb, int(good.sum()), int((~good).sum()))
    if best:
        out.update({"thr": best[0], "wA": best[1] * 100, "wB": best[2] * 100, "nA": best[3], "nB": best[4],
                    "pctGood": best[3] / len(xs) * 100})
    return out


CANDS = [  # (key, direction, label, unit) — things a player controls in the first 15 minutes
    ("feudal", -1, "Feudal Age time", "s"), ("d_feudal", -1, "Feudal Age vs enemy", "s"),
    ("castle", -1, "Castle Age time", "s"),
    ("v5", 1, "Villagers at 5 min", ""), ("v8", 1, "Villagers at 8 min", ""), ("v10", 1, "Villagers at 10 min", ""),
    ("v15", 1, "Villagers at 15 min", ""), ("d_v10", 1, "Villager lead at 10 min", ""),
    ("r10", 1, "Gather rate at 10 min", "/min"), ("r15", 1, "Gather rate at 15 min", "/min"),
    ("d_r10", 1, "Gather-rate lead at 10 min", "/min"),
    ("m10", 1, "Military at 10 min", ""), ("m15", 1, "Military at 15 min", ""),
    ("vl10", -1, "Villagers lost by 10 min", ""), ("vl15", -1, "Villagers lost by 15 min", ""),
    ("tc2", 1, "Second Town Center by 15 min", ""), ("tc2_t", -1, "Second Town Center time", "s"),
    ("first_mil", -1, "First military unit", "s"), ("army10", 1, "Military units by 10 min", ""),
    ("stable_t", -1, "First Stable", "s"), ("range_t", -1, "First Archery Range", "s"),
    ("barracks_t", -1, "First Barracks", "s"), ("smith_t", -1, "First Blacksmith", "s"),
    ("apm", 1, "APM", ""),
]

report = {"n_rows": len(rows), "n_games": len({r["id"] for r in rows}), "n_gap": len({r["id"] for r in rows if r["gap"] is not None}),
          "players": {}}
for name in [p["name"] for p in cfg["players"]]:
    sub = [r for r in rows if r["name"] == name]
    civs = defaultdict(int)
    for r in sub:
        civs[r["civ"]] += 1
    res = []
    for k, d, label, unit in CANDS:
        e = evaluate(sub, k, d)
        if e:
            e.update({"label": label, "unit": unit, "dir": d}); res.append(e)
    main = max(civs, key=civs.get)
    civres = []
    for k, d, label, unit in CANDS:
        e = evaluate([r for r in sub if r["civ"] == main], k, d)
        if e:
            e.update({"label": label, "unit": unit, "dir": d}); civres.append(e)
    report["players"][name] = {"n": len(sub), "w": sum(r["win"] for r in sub), "civs": dict(civs), "main": main,
                               "all": res, "mainciv": civres}

# ---------------------------------------------------------------- squad: does a fast-Feudal or double-boom split matter?
by = defaultdict(list)
for r in rows:
    by[r["id"]].append(r)
pair = []
for gid, rs in by.items():
    if len(rs) < 2:
        continue
    fe = [r["f"]["feudal"] for r in rs]; vv = [r["f"]["v10"] for r in rs]; ml = [r["f"]["m10"] for r in rs]
    if None in fe or None in vv or None in ml:
        continue
    pair.append({"win": rs[0]["win"], "gap": rs[0]["gap"], "f_spread": max(fe) - min(fe), "v10_min": min(vv),
                 "m10_max": max(ml), "m10_min": min(ml), "both_tc2": int(all(r["f"]["tc2"] == 1 for r in rs)),
                 "any_tc2": int(any(r["f"]["tc2"] == 1 for r in rs)),
                 "vl10_sum": sum(r["f"]["vl10"] or 0 for r in rs)})
squad = []
for k, d, label in (("f_spread", -1, "Feudal timing spread between teammates"), ("v10_min", 1, "Lowest teammate villagers at 10 min"),
                    ("m10_max", 1, "Biggest teammate army at 10 min"), ("m10_min", 1, "Smallest teammate army at 10 min"),
                    ("any_tc2", 1, "Anyone builds a second Town Center by 15"), ("both_tc2", 1, "Both build a second Town Center"),
                    ("vl10_sum", -1, "Team villagers lost by 10 min")):
    e = evaluate([{"f": p, "win": p["win"], "gap": p["gap"]} for p in pair], k, d)
    if e:
        e.update({"label": label, "dir": d}); squad.append(e)
report["squad"] = {"n": len(pair), "feats": squad}

if "--json" in sys.argv:
    json.dump(report, open(os.path.join(ROOT, "data", "trends.json"), "w"), indent=1, default=float)


def line(e):
    s = f"  {e['label']:<36} n={e['n']:>3} win med {e['win_med']!s:>7} loss med {e['loss_med']!s:>7} | last30 {e['now']!s:>7} before {e['before']!s:>7}"
    if "or" in e:
        s += f" | adjOR {e['or']:.2f} [{e['lo']:.2f}-{e['hi']:.2f}] nG={e['nG']}"
    if "thr" in e:
        s += f" | {'>=' if e['dir'] > 0 else '<='}{e['thr']:.0f}: {e['wA']:.0f}% (n{e['nA']}) vs {e['wB']:.0f}% (n{e['nB']})"
    return s


print(f"rows {report['n_rows']} games {report['n_games']} with MMR gap {report['n_gap']}")
for n, p in report["players"].items():
    print(f"\n== {n}: {p['n']} games, {p['w']} wins, civs {p['civs']}")
    for e in sorted(p["all"], key=lambda e: -(e.get("or", 1) and math.log(e.get("lo", 1e-9)))):
        print(line(e))
    print(f" -- {p['main']} only")
    for e in sorted(p["mainciv"], key=lambda e: -math.log(e.get("lo", 1e-9))):
        print(line(e))
print(f"\n== squad pairs: {report['squad']['n']}")
for e in report["squad"]["feats"]:
    print(line(e))
