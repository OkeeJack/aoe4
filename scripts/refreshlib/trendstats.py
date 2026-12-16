"""MMR-adjusted win trends from scripts/trends.py, as functions the refresh can call.

The odds ratio is per 1 SD of the stat, with the team MMR gap held constant.
A threshold is the split between the 25th and 75th percentile with the biggest
win-rate gap. It is a starting point, not a target that was tested on new games.
"""
import csv
import math
from collections import defaultdict

import numpy as np

MIN_SIDE = 25
# These mostly record that the game was already won or lost, so they are a poor thing to "work on".
OUTCOME = {
    "vl15": "Villagers lost by 15 minutes mostly record that the game was already going against you.",
    "m15": "Military score at 15 minutes mostly records fights that have already happened.",
}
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


def gap_from_csv(path):
    gap = {}
    if not path:
        return gap
    with open(path) as f:
        for r in csv.DictReader(f):
            if r["mmr_gap"] not in ("", "None"):
                gap[r["id"]] = float(r["mmr_gap"])
    return gap


def med(v):
    v = [x for x in v if x is not None]
    return float(np.median(v)) if v else None


def logit(X, y, iters=50, ridge=1e-3):
    X = np.column_stack([np.ones(len(y)), X])
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        W = p * (1 - p)
        H = X.T @ (X * W[:, None]) + ridge * np.eye(len(w))
        g = X.T @ (y - p) - ridge * w
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-8:
            break
    se = np.sqrt(np.diag(np.linalg.inv(H)))
    return w, se


def player_rows(cache, keys, name_by_id, gap_by_id):
    """One row per squad player in a cached game. Same fields scripts/trends.py used."""
    ix = {k: i for i, k in enumerate(keys)}
    rows = []
    for gid, g in cache.items():
        if "p" not in g:
            continue
        ps = g["p"]
        sq = [pid for pid in ps if pid in name_by_id]
        if not sq:
            continue
        team = ps[sq[0]].get("team")
        mine = [p for p in ps.values() if p.get("team") == team]
        opp = [p for p in ps.values() if p.get("team") != team]
        res = ps[sq[0]].get("res")
        if res not in ("win", "loss") or not opp:
            continue
        for pid in sq:
            me = ps[pid]
            m = me["m"]
            f = {k: m[ix[k]] for k in keys}
            om = {k: med([o["m"][ix[k]] for o in opp]) for k in keys}
            for k in ("feudal", "castle", "v5", "v10", "v15", "r10", "r15", "m10", "m15", "apm"):
                f["d_" + k] = None if f[k] is None or om[k] is None else f[k] - om[k]
            vd = me.get("vd")
            f["vl10"] = sum(vd[:10]) if vd else None
            f["vl15"] = sum(vd[:15]) if vd else None
            cv = me.get("cv") or []
            f["v8"] = cv[8] if len(cv) > 8 else None
            bo = me.get("bo") or {}
            bd = bo.get("bd") or {}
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
            rows.append({"id": gid, "name": name_by_id[pid], "civ": me.get("civ"), "win": 1 if res == "win" else 0,
                         "size": len(mine), "gap": gap_by_id.get(gid), "f": f})
    rows.sort(key=lambda r: int(r["id"]))
    return rows


def evaluate(sub, k, d):
    """d=+1 higher is better, -1 lower is better. MMR-adjusted OR per 1 SD, and a data-chosen threshold."""
    xs = [(r["f"].get(k), r["win"], r["gap"]) for r in sub if r["f"].get(k) is not None]
    if len(xs) < 2 * MIN_SIDE:
        return None
    x = np.array([a for a, _, _ in xs], float)
    y = np.array([b for _, b, _ in xs], float)
    if x.std() == 0:
        return None
    out = {"k": k, "n": len(xs), "win_med": med([a for a, b, _ in xs if b]), "loss_med": med([a for a, b, _ in xs if not b]),
           "now": med([a for a, _, _ in xs[-30:]]), "before": med([a for a, _, _ in xs[:-30]])}
    gx = [(a, b, c) for a, b, c in xs if c is not None]
    if len(gx) >= 2 * MIN_SIDE:
        xa = np.array([a for a, _, _ in gx], float)
        ya = np.array([b for _, b, _ in gx], float)
        ga = np.array([c for _, _, c in gx], float)
        sd = xa.std() or 1
        w, se = logit(np.column_stack([(ga - ga.mean()) / (ga.std() or 1), (xa - xa.mean()) / sd]), ya)
        b = w[2] * d
        out.update({"nG": len(gx), "or": math.exp(b), "lo": math.exp(b - 1.96 * se[2]), "hi": math.exp(b + 1.96 * se[2]), "sd": sd})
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


def build_report(cache, keys, players, gap_by_id):
    """Full report, including the printout scripts/trends.py shows. players is [{name, id}, ...]."""
    name_by_id = {str(p["id"]): p["name"] for p in players}
    rows = player_rows(cache, keys, name_by_id, gap_by_id)
    report = {"n_rows": len(rows), "n_games": len({r["id"] for r in rows}), "n_gap": len({r["id"] for r in rows if r["gap"] is not None}),
              "players": {}}
    for name in [p["name"] for p in players]:
        sub = [r for r in rows if r["name"] == name]
        civs = defaultdict(int)
        for r in sub:
            civs[r["civ"]] += 1
        res = []
        for k, d, label, unit in CANDS:
            e = evaluate(sub, k, d)
            if e:
                e.update({"label": label, "unit": unit, "dir": d})
                res.append(e)
        main = max(civs, key=civs.get) if civs else None
        civres = []
        if main:
            for k, d, label, unit in CANDS:
                e = evaluate([r for r in sub if r["civ"] == main], k, d)
                if e:
                    e.update({"label": label, "unit": unit, "dir": d})
                    civres.append(e)
        report["players"][name] = {"n": len(sub), "w": sum(r["win"] for r in sub), "civs": dict(civs), "main": main,
                                   "all": res, "mainciv": civres}
    by = defaultdict(list)
    for r in rows:
        by[r["id"]].append(r)
    pair = []
    for gid, rs in by.items():
        if len(rs) < 2:
            continue
        fe = [r["f"]["feudal"] for r in rs]
        vv = [r["f"]["v10"] for r in rs]
        ml = [r["f"]["m10"] for r in rs]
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
            e.update({"label": label, "dir": d})
            squad.append(e)
    report["squad"] = {"n": len(pair), "feats": squad}
    report["_rows"] = rows
    return report


def effect_clear(e):
    """The 95% interval is entirely above 1: better play on this stat goes with winning, after MMR."""
    return e.get("lo") is not None and e["lo"] > 1


def bad_side(e):
    """The recent value is on the worse side of the data-chosen threshold."""
    if e.get("now") is None or e.get("thr") is None:
        return False
    return e["now"] < e["thr"] if e["dir"] > 0 else e["now"] > e["thr"]


def slim_effect(e):
    """Page-sized effect. Thresholds stay, labelled as a starting point by the UI."""
    out = {
        "k": e["k"], "label": e["label"], "unit": e.get("unit") or "", "dir": e["dir"], "n": e["n"],
        "nG": e.get("nG"), "or": None if "or" not in e else round(e["or"], 2),
        "lo": None if "lo" not in e else round(e["lo"], 2), "hi": None if "hi" not in e else round(e["hi"], 2),
        "sd": None if e.get("sd") is None else round(e["sd"], 1),
        "thr": None if e.get("thr") is None else round(e["thr"], 1),
        "wA": None if e.get("wA") is None else round(e["wA"]), "wB": None if e.get("wB") is None else round(e["wB"]),
        "nA": e.get("nA"), "nB": e.get("nB"),
        "clear": effect_clear(e), "badSide": bad_side(e),
    }
    if e["k"] in OUTCOME:
        out["outcome"] = OUTCOME[e["k"]]
    return out


def slim_for_page(report, focus_keys):
    """Drop the bulky per-civ reprint and anything without an MMR-adjusted odds ratio."""
    players = {}
    focus = {}
    for name, p in report["players"].items():
        effects = [slim_effect(e) for e in p["all"] if e.get("or") is not None]
        effects.sort(key=lambda e: (-(e["clear"]), -(e["lo"] or 0)))
        players[name] = effects
        focus[name] = sorted({e["k"] for e in effects if e["clear"] and not e.get("outcome") and e["k"] in focus_keys})
    return {"minSide": MIN_SIDE, "players": players, "focus": focus}


def line(e):
    s = f"  {e['label']:<36} n={e['n']:>3} win med {e['win_med']!s:>7} loss med {e['loss_med']!s:>7} | last30 {e['now']!s:>7} before {e['before']!s:>7}"
    if "or" in e:
        s += f" | adjOR {e['or']:.2f} [{e['lo']:.2f}-{e['hi']:.2f}] nG={e['nG']}"
    if "thr" in e:
        s += f" | {'>=' if e['dir'] > 0 else '<='}{e['thr']:.0f}: {e['wA']:.0f}% (n{e['nA']}) vs {e['wB']:.0f}% (n{e['nB']})"
    return s
