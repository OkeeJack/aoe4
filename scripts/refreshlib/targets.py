"""Tracked targets, self-scouting and the suggested build for each target.

Progress and the hit check use one window: the games since the target was set,
the most recent 10 of them once there are more. A target counts as hit when
that window is full and its median reaches the target. The next refresh then
picks a new one.
"""
import collections, math, statistics
from collections import defaultdict

import numpy as np

from refreshlib.statsutil import med
from refreshlib.summaries import M_KEYS

FOCUS_KEYS = {"feudal": (-1, 5), "castle": (-1, 5), "v10": (1, 1), "v15": (1, 1), "r10": (1, 50), "r15": (1, 50), "m15": (1, 25)}
RECENT = 20
HIT_N = 10


def measure_target(values, target, direction, need=HIT_N):
    """Median that drives both the progress bar and the hit check.

    values are the stat in games since the target was set, oldest first.
    The window is the most recent `need` of those games, or all of them when
    fewer have been played. The target is hit only once the window is full
    and that median has reached it (direction 1: higher, -1: lower).
    """
    window = values[-need:]
    m = med(window)
    reached = m is not None and (m - target) * direction >= 0
    return {"med": m, "n": len(window), "since": len(values), "need": need, "hit": len(values) >= need and reached}


def apply_targets(names, games, cache, targets, now, tz, id_by, details, trend_focus=None):
    """Update targets in place and attach focus, scout and recentN to details.

    Returns (summ, KST, focus, IDX, mval) for the later metric stages.
    """
    NAMES = names
    TZ = tz
    ID_BY = id_by
    IDX = {k: i for i, k in enumerate(M_KEYS)}
    today = now.astimezone(TZ).strftime("%Y-%m-%d")
    summ = {}          # player -> [(game row, my summary, enemy summaries)] in time order
    for name in NAMES:
        pid, a = str(ID_BY[name]), []
        for r in games:
            c = cache.get(str(r["id"]))
            if not c or c.get("missing") or pid not in (c.get("p") or {}):
                continue
            me = c["p"][pid]
            opp = [v for v in c["p"].values() if v.get("team") is not None and v.get("team") != me.get("team")]
            if opp:
                a.append((r, me, opp))
        summ[name] = a
    mval = lambda x, k: x[1]["m"][IDX[k]]
    fam = lambda k: k[0] if k[0] in "rv" else k            # r10/r15 and v10/v15 count as one stat
    nice = lambda v, step, d: (math.floor if d < 0 else math.ceil)(v / step - 1e-9 * d) * step


    def kstats(a, k):
        allv = [mval(x, k) for x in a if mval(x, k) is not None]
        if len(allv) < 20:
            return None
        q = statistics.quantiles(allv, n=4)
        return {"iqr": (q[2] - q[0]) or 1, "win": med([mval(x, k) for x in a if x[0]["win"]]), "loss": med([mval(x, k) for x in a if not x[0]["win"]]),
                "opp": med([med([o["m"][IDX[k]] for o in x[2]]) for x in a]), "now": med([mval(x, k) for x in a[-RECENT:]])}


    # ---------------------------------------------------------------- self-scouting (Players tab)
    # For each player and early-game stat: how often they beat the enemy team's median in the same game
    # (same lobby, so roughly the same MMR), their numbers in wins and losses, the rest of the squad's median,
    # and how much the stat predicts their wins with the MMR gap held constant (logistic, per IQR).
    # Strength / weakness = beat rate clearly above / below 50%. The stats that predict wins most get
    # per-game series for the over-time charts and win rate by range.
    SC_KEYS = [("feudal", -1, 0), ("castle", -1, 0), ("v10", 1, 600), ("r10", 1, 600), ("m10", 1, 600),
               ("v15", 1, 900), ("r15", 1, 900), ("m15", 1, 900), ("vl15", -1, 900), ("apm", 1, 0)]
    SC_MIN = 30          # games with the stat needed to judge it
    SC_Z = 2.0           # binomial z needed to call a strength or weakness
    SC_CHARTS = 4


    def sc_val(me, k):
        if k == "vl15":
            h = me.get("vd")
            return sum(h[:15]) if h else None
        return me["m"][IDX[k]]


    def sc_logit(Xm, ym, lam=1.0):
        w, pen = np.zeros(Xm.shape[1]), np.full(Xm.shape[1], lam)
        pen[0] = 0
        for _ in range(50):
            p = 1 / (1 + np.exp(-Xm @ w))
            H = (Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen)
            step = np.linalg.solve(H, Xm.T @ (ym - p) - pen * w)
            w += step
            if np.max(np.abs(step)) < 1e-8:
                break
        p = 1 / (1 + np.exp(-Xm @ w))
        cov = np.linalg.inv((Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen))
        return w, np.sqrt(np.diag(cov))


    sc_fam = lambda k: k[:-2] if k[-2:].isdigit() and k not in ("vl15",) else k      # r10/r15, v10/v15, m10/m15 share a family
    scout = {}
    for name in NAMES:
        out, a = {}, summ[name]
        for k, d, need in SC_KEYS:
            rs = [(x[0], sc_val(x[1], k), med([sc_val(o, k) for o in x[2]])) for x in a if (x[0]["dur"] or 0) >= need]
            rs = [x for x in rs if x[1] is not None]
            if len(rs) < SC_MIN:
                continue
            vals = [v for _, v, _ in rs]
            q = statistics.quantiles(vals, n=4)
            iqr = (q[2] - q[0]) or 1
            vs = [(v, o) for _, v, o in rs if o is not None]
            beat = sum(1 if d * (v - o) > 0 else .5 if v == o else 0 for v, o in vs)
            nb = len(vs)
            bz = (beat - nb / 2) / math.sqrt(nb / 4) if nb else 0
            mw, ml = med([v for r, v, _ in rs if r["win"]]), med([v for r, v, _ in rs if not r["win"]])
            others = [sc_val(x[1], k) for n2 in NAMES if n2 != name for x in summ[n2] if (x[0]["dur"] or 0) >= need]
            # win ~ MMR gap + stat (in IQRs, sign so that higher = better)
            mr = [(r, v) for r, v, _ in rs if r["tm"] and r["om"]]
            imp = ise = None
            if len(mr) >= SC_MIN and len({r["win"] for r, _ in mr}) == 2:
                mid = statistics.median(vals)
                Xm = np.array([[1.0, (r["tm"] - r["om"]) / 100, d * (v - mid) / iqr] for r, v in mr])
                w_, se_ = sc_logit(Xm, np.array([r["win"] for r, _ in mr], dtype=float))
                imp, ise = float(w_[2]), float(se_[2])
            at = [r["win"] for r, v, _ in rs if mw is not None and d * (v - mw) >= 0]
            below = [r["win"] for r, v, _ in rs if mw is not None and d * (v - mw) < 0]
            # win rate by range: five equal-count bins, best values last
            srt = sorted(rs, key=lambda x: d * x[1])
            bins = []
            for b in range(5):
                ch = srt[b * len(srt) // 5:(b + 1) * len(srt) // 5]
                if ch:
                    bins.append([ch[0][1], ch[-1][1], len(ch), sum(r["win"] for r, _, _ in ch)])
            cls = "strength" if bz >= SC_Z and beat / nb >= .55 else "weakness" if bz <= -SC_Z and beat / nb <= .45 else "even"
            out[k] = {"dir": d, "n": len(rs), "nW": sum(r["win"] for r, _, _ in rs), "all": med(vals), "now": med(vals[-RECENT:]),
                      "win": mw, "loss": ml, "opp": med([o for _, o in vs]), "squad": med(others), "iqr": round(iqr, 1),
                      "beat": round(100 * beat / nb, 1) if nb else None, "beatN": nb, "beatZ": round(bz, 2),
                      "imp": None if imp is None else round(imp, 3), "impZ": None if imp is None or not ise else round(imp / ise, 2),
                      "atW": [len(at), sum(at)], "belowW": [len(below), sum(below)], "bins": bins, "cls": cls}
        # chart the stats that predict wins most (one per family; APM left out, it isn't a thing to practise)
        ranked = sorted([k for k in out if k != "apm" and out[k]["impZ"] is not None], key=lambda k: -out[k]["impZ"])
        keys, fams = [], set()
        for k in ranked:
            if sc_fam(k) not in fams and len(keys) < SC_CHARTS - 1:
                keys.append(k)
                fams.add(sc_fam(k))
        scout[name] = {"stats": out, "charts": keys}


    focus, KST = {}, {}
    for name in NAMES:
        a = summ[name]
        KST[name] = {k: kstats(a, k) for k in list(FOCUS_KEYS) + ["vlost", "kd"]}
        if len(a) < 30:
            continue
        T = targets.setdefault(name, [])
        for t in T:
            if not t.get("hit"):
                pv = [mval(x, t["k"]) for x in a if x[0]["local"].strftime("%Y-%m-%d") >= t["set"] and mval(x, t["k"]) is not None]
                if measure_target(pv, t["target"], t["dir"])["hit"]:
                    t["hit"] = today
        active = [t for t in T if not t.get("hit")]
        cands = []
        for k, (d, step) in FOCUS_KEYS.items():
            st_ = KST[name][k]
            if not st_ or None in (st_["win"], st_["loss"], st_["opp"], st_["now"]):
                continue
            sep = d * (st_["win"] - st_["loss"]) / st_["iqr"]
            tgt = nice(max(st_["win"] * d, st_["opp"] * d) * d, step, d)
            if sep < .1 or (tgt - st_["now"]) * d < step:      # doesn't matter for winning, or already there
                continue
            sc_ = scout[name]["stats"].get(k) or {}
            bonus = (.3 if sc_.get("cls") == "weakness" else 0) + .1 * max(0, min(4, sc_.get("impZ") or 0))   # weaknesses that decide games first
            if trend_focus and k in trend_focus.get(name, ()):   # features.trends: MMR-adjusted interval excludes no effect
                bonus += 0.35
            cands.append((sep + .5 * d * (st_["opp"] - st_["now"]) / st_["iqr"] + bonus, k, st_, tgt))
        early = {fam(k): k for _, k, _, _ in sorted(cands, key=lambda x: x[1][-2:] if x[1][-2:].isdigit() else "99", reverse=True)}
        cands = [x for x in cands if fam(x[1]) not in "rv" or early[fam(x[1])] == x[1]]    # 10-min stat over 15-min when both qualify
        used = {fam(t["k"]) for t in active}
        for _, k, st_, tgt in sorted(cands, key=lambda x: -x[0]):
            if len(active) >= 2:
                break
            if fam(k) in used or any(t["k"] == k and t.get("hit") == today for t in T):
                continue
            t = {"k": k, "dir": FOCUS_KEYS[k][0], "base": st_["now"], "target": tgt, "set": today,
                 "win": st_["win"], "loss": st_["loss"], "opp": st_["opp"]}
            T.append(t)
            active.append(t)
            used.add(fam(k))
        out = []
        for t in T:
            k = t["k"]
            pv = [(x[0]["local"].strftime("%Y-%m-%d"), mval(x, k)) for x in a if x[0]["local"].strftime("%Y-%m-%d") >= t["set"] and mval(x, k) is not None]
            blocks = [[pv[min(len(pv) - 1, i + 9)][0], med([v for _, v in pv[i:i + 10]]), len(pv[i:i + 10])] for i in range(0, len(pv), 10)]
            vals = [v for _, v in pv]
            meas = measure_target(vals, t["target"], t["dir"])
            out.append({**t, "now": KST[name][k]["now"] if KST[name][k] else None, "nSince": len(pv),
                        "sinceMed": med(vals), "progMed": meas["med"], "progN": meas["n"], "need": meas["need"],
                        "blocks": blocks, "last": None})
        focus[name] = out
    details["focus"] = focus
    # tie targets to the scouting: say why each was picked, and chart every active target's stat
    for name in NAMES:
        sc = scout[name]
        for t in focus.get(name, []):
            st_ = sc["stats"].get(t["k"])
            if st_:
                t["why"] = {"cls": st_["cls"], "beat": st_["beat"], "beatN": st_["beatN"], "impZ": st_["impZ"], "atW": st_["atW"], "belowW": st_["belowW"]}
            if not t.get("hit") and t["k"] in sc["stats"] and t["k"] not in sc["charts"] and len(sc["charts"]) < SC_CHARTS:
                sc["charts"].append(t["k"])
    details["scout"] = {"z": SC_Z, "min": SC_MIN, "players": scout}


    # ---------------------------------------------------------------- suggested build for each target
    # Built from the player's own games (main civ when there are enough) that reached the target, against
    # their other games: villager milestones, age-ups and landmark, first army, and (games read since v7)
    # upgrade and building timings. Every step is a median from those games.
    def vil_time(cv, n):
        if not cv:
            return None
        for i, v in enumerate(cv[:16]):
            if v is not None and v >= n:
                if i == 0:
                    return 0
                p0 = cv[i - 1] or 0
                return round(60 * (i - 1) + 60 * (n - p0) / max(1, v - p0))
        return None


    def mode(xs):
        xs = [x for x in xs if x]
        return collections.Counter(xs).most_common(1)[0][0] if xs else None


    def first_army(bo):
        u = [(v[4], n) for n, v in (bo.get("u") or {}).items() if v[4] is not None]
        return min(u) if u else (None, None)


    def build_guide(name, k, thr, d):
        need = dict((kk, nn) for kk, _, nn in SC_KEYS).get(k, 0)
        a = [x for x in summ[name] if (x[0]["dur"] or 0) >= need and sc_val(x[1], k) is not None and x[1].get("bo")]
        main = mode([x[1].get("civ") for x in a])
        am = [x for x in a if x[1].get("civ") == main]
        pool, civ_ = (am, main) if len(am) >= 20 else (a, None)
        g = [x for x in pool if d * (sc_val(x[1], k) - thr) >= 0]
        lvl = "target"
        if len(g) < 8:
            thr = med([sc_val(x[1], k) for x in pool if x[0]["win"]])
            if thr is None:
                return None
            g, lvl = [x for x in pool if d * (sc_val(x[1], k) - thr) >= 0], "wins"
        b = [x for x in pool if x not in g]
        if len(g) < 8 or len(b) < 8:
            return None
        out = {"civ": civ_, "thr": thr, "lvl": lvl, "n": [len(g), len(b)]}
        vil = []
        for n in (10, 20, 30, 40, 50):
            tg = [vil_time(x[1].get("cv"), n) for x in g]
            if sum(t is not None for t in tg) >= .6 * len(g):
                vil.append([n, med(tg), med([vil_time(x[1].get("cv"), n) for x in b])])
        out["vil"] = vil
        # per-minute medians, 0-15 min, for the guide's villager and resource columns (stone isn't in the summary)
        at = lambda arr, i: arr[i] if arr and len(arr) > i else None
        out["curve"] = {"vil": [med([at(x[1].get("cv"), i) for x in g]) for i in range(16)],
                        **{r: [med([at((x[1].get("rr") or {}).get(r), i) for x in g]) for i in range(16)] for r in ("food", "wood", "gold")}}
        fe = lambda xs: med([x[1]["m"][IDX["feudal"]] for x in xs])
        lm1 = mode([next((l[1] for l in x[1]["bo"]["lm"] if l[0] == 1), None) for x in g])
        out["feudal"] = [fe(g), fe(b), lm1]
        ca = lambda xs: [x[1]["m"][IDX["castle"]] for x in xs if (x[0]["dur"] or 0) >= 900]
        cg, cb = ca(g), ca(b)
        if sum(v is not None for v in cg) >= .5 * len(cg) > 0:
            out["castle"] = [med(cg), med(cb), round(100 * sum(v is not None and v <= 900 for v in cg) / len(cg)), round(100 * sum(v is not None and v <= 900 for v in cb) / max(1, len(cb)))]
        fa = lambda xs: [first_army(x[1]["bo"]) for x in xs]
        ag, ab = fa(g), fa(b)
        by10 = lambda xs: med([sum(v[1] for v in (x[1]["bo"].get("u") or {}).values()) for x in xs])
        out["army"] = [mode([n for _, n in ag]), med([t for t, _ in ag]), med([t for t, _ in ab]), by10(g), by10(b)]
        # upgrades and buildings: only games read with the newer format have them
        gu, bu = [x for x in g if "up" in x[1]["bo"]], [x for x in b if "up" in x[1]["bo"]]
        out["cov"] = [sum(1 for x in pool if "up" in x[1]["bo"]), len(pool)]
        if len(gu) >= 8 and len(bu) >= 8:
            names = collections.Counter(n for x in gu for n, t in x[1]["bo"]["up"].items() if t <= 900)
            ups = []
            for n, c in names.items():
                if c >= .4 * len(gu):
                    tg = [x[1]["bo"]["up"][n] for x in gu if x[1]["bo"]["up"].get(n, 1e9) <= 900]
                    tb = [x[1]["bo"]["up"][n] for x in bu if x[1]["bo"]["up"].get(n, 1e9) <= 900]
                    ups.append([n, med(tg), round(100 * c / len(gu)), round(100 * len(tb) / len(bu)), med(tb)])
            out["up"] = sorted(ups, key=lambda r: r[1])[:10]
            names = collections.Counter(n for x in gu for n, v in x[1]["bo"]["bd"].items() if v[3] is not None and v[3] <= 600)
            bds = []
            for n, c in names.items():
                if c >= .5 * len(gu):
                    cnt = lambda xs: med([(x[1]["bo"]["bd"].get(n) or [0, 0, 0])[2] for x in xs])
                    tg = [x[1]["bo"]["bd"][n][3] for x in gu if n in x[1]["bo"]["bd"]]
                    tb = [x[1]["bo"]["bd"][n][3] for x in bu if n in x[1]["bo"]["bd"]]
                    bds.append([n, med(tg), cnt(gu), cnt(bu), med(tb)])
            out["bd"] = sorted(bds, key=lambda r: r[1])[:10]
        return out


    for name in NAMES:
        for t in focus.get(name, []):
            if not t.get("hit") and t["k"] in FOCUS_KEYS:
                t["build"] = build_guide(name, t["k"], t["target"], FOCUS_KEYS[t["k"]][0])
    details["recentN"] = RECENT

    return summ, KST, focus, IDX, mval
