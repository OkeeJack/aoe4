"""Time windows and per-civ slices for the page. Built only when features.windows is on.

All time stays the existing JSON. This module adds Last 90 days, and either the
current season or the last 6 months, plus a per-civ cut where the sample allows.
"""
import math
import statistics
from collections import defaultdict
from datetime import timedelta

import numpy as np

from refreshlib.statsutil import MIN_GAMES, med
from refreshlib.summaries import M_KEYS, unit_class

# Same rules as the Players-tab scout, without the per-game chart series.
SC_KEYS = [("feudal", -1, 0), ("castle", -1, 0), ("v10", 1, 600), ("r10", 1, 600), ("m10", 1, 600),
           ("v15", 1, 900), ("r15", 1, 900), ("m15", 1, 900), ("vl15", -1, 900), ("apm", 1, 0)]
SC_MIN = 30
SC_Z = 2.0
RECENT = 20
MIN_MAP_N = 15
ARMY = ("Infantry", "Ranged", "Cavalry", "Siege", "Other")
IDX = {k: i for i, k in enumerate(M_KEYS)}
# Benchmarks the Before Game tab actually draws.
BENCH = {
    "10": [("feudal", -1), ("v10", 1), ("r10", 1), ("m10", 1), ("vl10", -1)],
    "15": [("castle", -1), ("v15", 1), ("r15", 1), ("m15", 1), ("vl15", -1)],
    "20": [("castle", -1), ("v20", 1), ("r20", 1), ("m20", 1), ("vl20", -1)],
}


def opening(bo):
    u = {n: v for n, v in (bo.get("u") or {}).items() if unit_class(n) in ARMY + ("Navy",)}
    if not any(v[0] for v in u.values()):
        return "boom"
    ten = sorted(((v[1], -(v[4] or 0), n) for n, v in u.items() if v[1]), reverse=True)
    if not ten:
        return "boom"
    top = [ten[0][2]] + ([ten[1][2]] if len(ten) > 1 and ten[1][0] >= .4 * ten[0][0] else [])
    return "+".join(sorted(top))


def _value(me, key):
    """The same early-game numbers the all-time benchmarks use."""
    if key == "vl15":
        h = me.get("vd")
        return sum(h[:15]) if h else None
    if key.startswith("vl") and key[2:].isdigit():
        h = me.get("vd")
        return sum(h[:int(key[2:])]) if h else None
    if key[0] == "v" and key[1:].isdigit():
        t = int(key[1:])
        cv = me.get("cv")
        if cv and t < len(cv):
            return cv[t]
        return me["m"][IDX[key]] if key in IDX else None
    if key[0] == "r" and key[1:].isdigit():
        t = int(key[1:])
        cr = me.get("cr")
        if cr and t < len(cr):
            return cr[t]
        return me["m"][IDX[key]] if key in IDX else None
    if key[0] == "m" and key[1:].isdigit():
        t = int(key[1:])
        cm = me.get("cm")
        if cm and t < len(cm) and cm[t] is not None:
            return cm[t]
        return me["m"][IDX[key]] if key in IDX else None
    if key in IDX:
        return me["m"][IDX[key]]
    return None


def _keep(game, spec, today):
    if "season" in spec:
        return game.get("season") == spec["season"]
    return game["local"].date() >= today - timedelta(days=spec["days"])


def choose_windows(games, now, tz):
    """This season when it has enough games, otherwise the last 6 months, plus the last 90 days."""
    today = now.astimezone(tz).date()
    seasons = [g.get("season") for g in games if g.get("season") is not None]
    latest = max(seasons) if seasons else None
    season_n = sum(1 for g in games if latest is not None and g.get("season") == latest)
    if latest is not None and season_n >= 15:
        season = {"id": "season", "label": "This season", "season": latest}
    else:
        season = {"id": "season", "label": "Last 6 months", "days": 180}
    return [season, {"id": "d90", "label": "Last 90 days", "days": 90}], today


def _agg(rows, key):
    m = defaultdict(lambda: [0, 0])
    for g in rows:
        ks = key(g)
        for k in (ks if isinstance(ks, list) else [ks]):
            if k is None or k == "":
                continue
            m[k][0] += 1
            m[k][1] += g["win"]
    return [[k, n, w] for k, (n, w) in sorted(m.items(), key=lambda kv: -kv[1][0])]


def _logit(Xm, ym, lam=1.0):
    w = np.zeros(Xm.shape[1])
    pen = np.full(Xm.shape[1], lam)
    pen[0] = 0
    for _ in range(50):
        p = 1 / (1 + np.exp(-np.clip(Xm @ w, -40, 40)))
        H = (Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen)
        step = np.linalg.solve(H, Xm.T @ (ym - p) - pen * w)
        w += step
        if np.max(np.abs(step)) < 1e-8:
            break
    p = 1 / (1 + np.exp(-np.clip(Xm @ w, -40, 40)))
    cov = np.linalg.inv((Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen))
    return w, np.sqrt(np.diag(cov))


def _scout(rows, squad_rows):
    """Strengths and weaknesses for one slice. rows are (game, me, opps)."""
    out = {}
    for k, d, need in SC_KEYS:
        rs = []
        for game, me, opps in rows:
            if (game.get("dur") or 0) < need:
                continue
            v = _value(me, k)
            if v is None:
                continue
            opp = [x for x in (_value(o, k) for o in opps) if x is not None]
            rs.append((game, v, med(opp) if opp else None))
        if len(rs) < SC_MIN:
            continue
        vals = [v for _, v, _ in rs]
        q = statistics.quantiles(vals, n=4)
        iqr = (q[2] - q[0]) or 1
        vs = [(v, o) for _, v, o in rs if o is not None]
        beat = sum(1 if d * (v - o) > 0 else .5 if v == o else 0 for v, o in vs)
        nb = len(vs)
        bz = (beat - nb / 2) / math.sqrt(nb / 4) if nb else 0
        mw = med([v for g, v, _ in rs if g["win"]])
        ml = med([v for g, v, _ in rs if not g["win"]])
        mr = [(g, v) for g, v, _ in rs if g.get("tm") and g.get("om")]
        imp = ise = None
        if len(mr) >= SC_MIN and len({g["win"] for g, _ in mr}) == 2:
            mid = statistics.median(vals)
            Xm = np.array([[1.0, (g["tm"] - g["om"]) / 100, d * (v - mid) / iqr] for g, v in mr])
            try:
                w, se = _logit(Xm, np.array([g["win"] for g, _ in mr], dtype=float))
                imp, ise = float(w[2]), float(se[2])
            except np.linalg.LinAlgError:
                imp = ise = None
        at = [g["win"] for g, v, _ in rs if mw is not None and d * (v - mw) >= 0]
        below = [g["win"] for g, v, _ in rs if mw is not None and d * (v - mw) < 0]
        cls = "strength" if bz >= SC_Z and beat / nb >= .55 else "weakness" if bz <= -SC_Z and beat / nb <= .45 else "even"
        out[k] = {"dir": d, "n": len(rs), "nW": sum(g["win"] for g, _, _ in rs), "all": med(vals), "now": med(vals[-RECENT:]),
                  "win": mw, "loss": ml, "opp": med([o for _, o in vs]), "iqr": round(iqr, 1),
                  "beat": round(100 * beat / nb, 1) if nb else None, "beatN": nb, "beatZ": round(bz, 2),
                  "imp": None if imp is None else round(imp, 3), "impZ": None if imp is None or not ise else round(imp / ise, 2),
                  "atW": [len(at), sum(at)], "belowW": [len(below), sum(below)], "cls": cls}
    return {"stats": out, "charts": []}


def _bench(rows):
    win = {}
    for t, keys in BENCH.items():
        block = {}
        for key, direction in keys:
            vals = []
            for game, me, _opps in rows:
                v = _value(me, key)
                if v is not None:
                    vals.append((game, v))
            wins = [v for g, v in vals if g["win"]]
            if len(wins) < 5:
                continue
            target = med(wins)
            hit = [g for g, v in vals if (v - target) * direction >= 0]
            miss = [g for g, v in vals if (v - target) * direction < 0]
            block[key] = {"v": target, "hit": [len(hit), sum(g["win"] for g in hit)], "miss": [len(miss), sum(g["win"] for g in miss)]}
        win[t] = {"bench": block}
    return win


def _opens(rows):
    by = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for game, me, _opps in rows:
        bo = me.get("bo")
        civ = me.get("civ")
        if not bo or not civ:
            continue
        cell = by[civ][opening(bo)]
        cell[0] += 1
        cell[1] += game["win"]
    return {c: sorted([[k, n, w] for k, (n, w) in v.items() if n >= 3], key=lambda r: -r[1])[:6] for c, v in by.items()}


def _attach(games, cache, names, name_to_id):
    """Per player: every game, and the games that have a summary for that player."""
    played = {n: [] for n in names}
    summed = {n: [] for n in names}
    for g in games:
        for n in names:
            if n in g.get("mem", {}):
                played[n].append(g)
        c = cache.get(str(g["id"]))
        if not c or c.get("missing") or not c.get("p"):
            continue
        for n in names:
            if n not in g.get("mem", {}):
                continue
            pid = str(name_to_id[n])
            me = c["p"].get(pid)
            if not me:
                continue
            opps = [v for v in c["p"].values() if v.get("team") is not None and v.get("team") != me.get("team")]
            summed[n].append((g, me, opps))
    return played, summed


def _civ_of(game, name):
    return (game.get("mem") or {}).get(name)


def _slice_player(name, played, summed, squad_summed):
    """All-civ numbers plus a per-civ cut where the civ has at least MIN_GAMES games."""
    # civ on the player row is mem[name]; played games are the player's own rows, which may not have "civ".
    # The normalised per-player row has civ, but the squad game row has mem. Use mem.
    base = {
        "total": [len(played), sum(g["win"] for g in played)],
        "map": _agg(played, lambda g: g.get("map"))[:20],
        "civ": _agg(played, lambda g: (g.get("mem") or {}).get(name))[:12],
        "oppCiv": _agg(played, lambda g: g.get("oc"))[:18],
        "scout": _scout(summed, squad_summed) if len(summed) >= SC_MIN else {"stats": {}, "charts": []},
        "byCiv": {},
    }
    civs = {c for g in played if (c := (g.get("mem") or {}).get(name))}
    for civ in civs:
        pg = [g for g in played if (g.get("mem") or {}).get(name) == civ]
        if len(pg) < MIN_GAMES:
            continue
        sg = [x for x in summed if (x[0].get("mem") or {}).get(name) == civ]
        entry = {"n": len(pg), "w": sum(g["win"] for g in pg), "nS": len(sg),
                 "total": [len(pg), sum(g["win"] for g in pg)],
                 "map": _agg(pg, lambda g: g.get("map"))[:12],
                 "civ": [[civ, len(pg), sum(g["win"] for g in pg)]],
                 "oppCiv": _agg(pg, lambda g: g.get("oc"))[:12]}
        if len(sg) >= SC_MIN:
            entry["scout"] = _scout(sg, squad_summed)
        if len(sg) >= MIN_GAMES:
            entry["win"] = _bench(sg)
            entry["openCiv"] = _opens(sg)
        base["byCiv"][civ] = entry
    return base


def _map_block(map_name, games, played, summed, names):
    mg = [g for g in games if g.get("map") == map_name]
    if len(mg) < 5:
        return None
    players = {}
    for name in names:
        pg = [g for g in played[name] if g.get("map") == map_name]
        if not pg:
            continue
        sg = [x for x in summed[name] if x[0].get("map") == map_name]
        all_sg = summed[name]
        use_map = len(sg) >= MIN_MAP_N
        rows = sg if use_map else all_sg
        entry = {"n": len(pg), "w": sum(g["win"] for g in pg), "nS": len(sg),
                 "bsrc": "map" if use_map else "all", "win": _bench(rows),
                 "civs": _agg(pg, lambda g: (g.get("mem") or {}).get(name))[:8],
                 "openCiv": _opens(sg if use_map else all_sg), "byCiv": {}}
        for civ, pack in _slice_player(name, pg, sg, []).get("byCiv", {}).items():
            # Map-specific civ bench only when this civ has enough summarised games here.
            if pack["nS"] >= MIN_GAMES:
                entry["byCiv"][civ] = {"n": pack["n"], "w": pack["w"], "nS": pack["nS"], "bsrc": "map",
                                       "win": pack.get("win") or _bench(sg), "openCiv": _opens([x for x in sg if (x[0].get("mem") or {}).get(name) == civ]),
                                       "civs": pack["civ"]}
        players[name] = entry
    return {"n": len(mg), "w": sum(g["win"] for g in mg), "players": players, "team": {}, "three": {}}


def build_windows(games, cache, names, name_to_id, now, tz):
    specs, today = choose_windows(games, now, tz)
    played, summed = _attach(games, cache, names, name_to_id)
    squad_summed = [x for n in names for x in summed[n]]
    # All time keeps the existing aggregates. Only the per-civ cut is extra.
    all_players = {}
    all_maps = {}
    for name in names:
        all_players[name] = {"byCiv": _slice_player(name, played[name], summed[name], squad_summed)["byCiv"]}
    for map_name in sorted({g.get("map") for g in games if g.get("map")}):
        block = _map_block(map_name, games, played, summed, names)
        if not block:
            continue
        all_maps[map_name] = {"players": {n: {"byCiv": p["byCiv"]} for n, p in block["players"].items()}}
    out = {"order": [{"id": "all", "label": "All time"}] + [{"id": s["id"], "label": s["label"]} for s in specs],
           "all": {"players": all_players, "maps": all_maps}}
    for spec in specs:
        sub_games = [g for g in games if _keep(g, spec, today)]
        sub_played = {n: [g for g in played[n] if _keep(g, spec, today)] for n in names}
        sub_summed = {n: [x for x in summed[n] if _keep(x[0], spec, today)] for n in names}
        sub_squad = [x for n in names for x in sub_summed[n]]
        players = {n: _slice_player(n, sub_played[n], sub_summed[n], sub_squad) for n in names}
        maps = {}
        for map_name in sorted({g.get("map") for g in sub_games if g.get("map")}):
            block = _map_block(map_name, sub_games, sub_played, sub_summed, names)
            if block:
                maps[map_name] = block
        out[spec["id"]] = {"label": spec["label"], "players": players, "maps": maps}
    return out
