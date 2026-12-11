"""Nightly refresh: pull every ranked team game for the squad from AoE4World,
then write data/summary.json (per-player stats) and data/analysis.json
(leaks, tilt check, win-predictor model) for the web app.

Usage: python scripts/refresh.py [--fixture DIR]
  --fixture DIR  read saved API responses from DIR instead of the network (for testing)
"""
import json, math, os, random, re, statistics, sys, time, urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "config.json")))
PLAYERS = CFG["players"]                      # [{"name":..., "id":...}]
NAMES = [p["name"] for p in PLAYERS]
BY_ID = {p["id"]: p["name"] for p in PLAYERS}
TZ = ZoneInfo(CFG.get("timezone", "America/Los_Angeles"))
API = "https://aoe4world.com/api/v0"
FIXTURE = sys.argv[sys.argv.index("--fixture") + 1] if "--fixture" in sys.argv else None


import urllib.error


def get(path, base=API, tries=4, timeout=60):
    if FIXTURE:
        fn = os.path.join(FIXTURE, path.strip("/").replace("/", "_").replace("?", "_").replace("&", "_").replace("=", "-") + ".json")
        return json.load(open(fn))
    for attempt in range(tries):
        try:
            req = urllib.request.Request(base + path, headers={"User-Agent": "aoe4-squad-scouting (github.com/OkeeJack/aoe4)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (404, 410) or attempt == tries - 1:
                raise
            time.sleep(int(e.headers.get("Retry-After") or 3 * (attempt + 1)) if e.code == 429 else 3 * (attempt + 1))
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(3 * (attempt + 1))


def pct(w, n):
    return 100.0 * w / n if n else 0.0


def wl(games):
    return [len(games), sum(g["win"] for g in games)]


def agg(games, key):
    """[[key, games, wins], ...] sorted by games desc; key may return a list."""
    m = defaultdict(lambda: [0, 0])
    for g in games:
        ks = key(g)
        for k in (ks if isinstance(ks, list) else [ks]):
            if k is None or k == "":
                continue
            m[k][0] += 1
            m[k][1] += g["win"]
    return [[k, n, w] for k, (n, w) in sorted(m.items(), key=lambda kv: -kv[1][0])]


def avg_mmr(ps):
    v = [p.get("mmr") for p in ps if p.get("mmr") is not None]
    return round(sum(v) / len(v)) if v else None


# ---------------------------------------------------------------- fetch
now = datetime.now(timezone.utc)
profiles, raw = {}, {}
for p in PLAYERS:
    prof = get(f"/players/{p['id']}")
    ratings = {}
    for size in ("2v2", "3v3", "4v4"):
        m = (prof.get("modes") or {}).get(f"rm_{size}_elo")
        if m and m.get("games_count"):
            ratings[size] = [m.get("rating"), m.get("max_rating"), m.get("rank"), m.get("games_count")]
    profiles[p["name"]] = {"id": p["id"], "ratings": ratings}
    page = 1
    while True:
        j = get(f"/players/{p['id']}/games?leaderboard=rm_team&limit=50&page={page}")
        for g in j.get("games", []):
            raw[g["game_id"]] = g
        if not j.get("next_page") or not j.get("games") or page >= 100:
            break
        page += 1
        if not FIXTURE:
            time.sleep(0.4)

# ---------------------------------------------------------------- normalise
games = []          # one per unique game, squad's side
per_player = defaultdict(list)
for g in raw.values():
    mine, opp = None, []
    for team in g["teams"]:
        ps = [x["player"] for x in team]
        if any(x["profile_id"] in BY_ID for x in ps):
            mine = ps
        else:
            opp += ps
    if not mine:
        continue
    res = next(x["result"] for x in mine if x["profile_id"] in BY_ID)
    if res not in ("win", "loss"):
        continue
    t = datetime.fromisoformat(g["started_at"].replace("Z", "+00:00"))
    local = t.astimezone(TZ)
    mem = {BY_ID[x["profile_id"]]: x["civilization"] for x in mine if x["profile_id"] in BY_ID}
    row = {"id": g["game_id"], "pid": next(x["profile_id"] for x in mine if x["profile_id"] in BY_ID), "t": t, "local": local, "dur": g.get("duration"), "map": g.get("map"),
           "size": len(mine), "kind": (g.get("kind") or "").replace("rm_", ""), "season": g.get("season"),
           "win": 1 if res == "win" else 0, "mem": mem, "tm": avg_mmr(mine), "om": avg_mmr(opp),
           "oc": [x["civilization"] for x in opp]}
    games.append(row)
    for x in mine:
        if x["profile_id"] in BY_ID:
            per_player[BY_ID[x["profile_id"]]].append({**row, "civ": x["civilization"], "mmr": x.get("mmr"),
                                                      "mates": [n for n in mem if n != BY_ID[x["profile_id"]]]})
games.sort(key=lambda r: r["t"])

# ---------------------------------------------------------------- summary.json
def dur_b(r):
    d = r["dur"]
    if not d:
        return None
    return "<15" if d < 900 else "15-30" if d <= 1800 else ">30"


def diff_b(r):
    if not (r["tm"] and r["om"]):
        return None
    d = r["om"] - r["tm"]
    return "opp -50+" if d < -50 else "opp -15..-50" if d < -15 else "even" if d <= 15 else "opp +15..50" if d <= 50 else "opp +50+"


max_season = max((r["season"] or 0) for r in games) if games else 0
players = {}
for name in NAMES:
    a = sorted(per_player[name], key=lambda r: r["t"], reverse=True)
    if not a:
        continue
    st = 0
    for r in a:
        if st == 0:
            st = 1 if r["win"] else -1
        elif (st > 0) == bool(r["win"]):
            st += 1 if st > 0 else -1
        else:
            break
    tl = {}
    for r in reversed(a):
        if r["mmr"]:
            tl[f"{r['kind']}|{r['t'].strftime('%Y-%m')}"] = r["mmr"]
    wd = [r["dur"] for r in a if r["win"] and r["dur"]]
    ld = [r["dur"] for r in a if not r["win"] and r["dur"]]
    mean = lambda v: round(sum(v) / len(v)) if v else None
    players[name] = {
        "total": wl(a), "last20": wl(a[:20]), "last50": wl(a[:50]),
        "recentS1415": wl([r for r in a if (r["season"] or 0) >= max_season - 1]),
        "first": a[-1]["t"].strftime("%Y-%m-%d"), "last": a[0]["t"].strftime("%Y-%m-%d"), "streak": st,
        "games90d": sum(1 for r in a if now - r["t"] <= timedelta(days=90)),
        "byKind": agg(a, lambda r: r["kind"]), "bySeason": agg(a, lambda r: str(r["season"])),
        "civ": agg(a, lambda r: r["civ"]), "map": agg(a, lambda r: r["map"])[:20],
        "dur": agg(a, dur_b), "diff": agg(a, diff_b), "oppCiv": agg(a, lambda r: r["oc"])[:18],
        "avgDurWin": mean(wd), "avgDurLoss": mean(ld), "avgDur": mean(wd + ld),
        "soloQ": wl([r for r in a if not r["mates"]]), "tl": tl,
    }

lineups = agg(games, lambda r: "+".join(sorted(r["mem"])))
summary = {"pulled_at": now.astimezone(TZ).strftime("%Y-%m-%d"), "profiles": profiles, "players": players,
           "squad": {"uniqueGames": len(games), "lineups": [l for l in lineups if l[1] >= 10], "h2h": 0, "duoCivPairs": []}}

# ---------------------------------------------------------------- sessions / tilt
sess, prev_end = -1, None
for r in games:
    if prev_end is None or (r["t"] - prev_end) > timedelta(minutes=90):
        sess += 1
    r["sess"] = sess
    prev_end = r["t"] + timedelta(seconds=r["dur"] or 1500)
by_sess = defaultdict(list)
for r in games:
    by_sess[r["sess"]].append(r)
for a in by_sess.values():
    for i, r in enumerate(a):
        r["gn"] = i + 1
        st = 0
        for k in range(i - 1, -1, -1):
            w = a[k]["win"]
            if st == 0:
                st = 1 if w else -1
            elif (st > 0) == bool(w):
                st += 1 if st > 0 else -1
            else:
                break
        r["streak"] = st

sel = lambda f: [r for r in games if f(r)]
analysis = {"n": len(games), "base": wl(games), "sessions": len(by_sess)}
analysis["byGameNo"] = [[("7+" if k == 7 else str(k)), *wl(sel(lambda r, k=k: r["gn"] >= 7 if k == 7 else r["gn"] == k))] for k in range(1, 8)]
analysis["byStreak"] = [[l, *wl(sel(f))] for l, f in [
    ("After 3+ losses", lambda r: r["streak"] <= -3), ("After 2 losses", lambda r: r["streak"] == -2),
    ("After 1 loss", lambda r: r["streak"] == -1), ("First game of the night", lambda r: r["gn"] == 1),
    ("After 1 win", lambda r: r["streak"] == 1), ("After 2 wins", lambda r: r["streak"] == 2),
    ("After 3+ wins", lambda r: r["streak"] >= 3)]]
analysis["byDay"] = [[d, *wl(sel(lambda r, d=d: r["local"].strftime("%a") == d))] for d in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]]
sl = []
for lab, f in [("1–3 games", lambda n: n <= 3), ("4–6 games", lambda n: 4 <= n <= 6), ("7–9 games", lambda n: 7 <= n <= 9), ("10+ games", lambda n: n >= 10)]:
    ss = [a for a in by_sess.values() if f(len(a))]
    sl.append([lab, len(ss), *wl([r for a in ss for r in a])])
analysis["sessLen"] = sl
stop = []
for k in (2, 3, 4):
    skipped = []
    for a in by_sess.values():
        run, stopped = 0, False
        for r in a:
            if stopped:
                skipped.append(r)
                continue
            run = 0 if r["win"] else run + 1
            stopped = run >= k
    stop.append([k, *wl(skipped)])
analysis["stop"] = stop


def gap(rs):
    v = [r["om"] - r["tm"] for r in rs if r["tm"] and r["om"]]
    return round(sum(v) / len(v), 1) if v else 0.0


analysis["gapCheck"] = {"after2L": gap(sel(lambda r: r["streak"] <= -2)), "after2W": gap(sel(lambda r: r["streak"] >= 2)), "all": gap(games)}
analysis["sessionsLog"] = [[a[0]["local"].strftime("%Y-%m-%d"), len(a), sum(r["win"] for r in a),
                            "+".join(n for n in NAMES if any(n in r["mem"] for r in a)),
                            "".join("W" if r["win"] else "L" for r in a)] for a in list(by_sess.values())[-12:][::-1]]

# ---------------------------------------------------------------- leaks
base = analysis["base"][1] / max(1, analysis["base"][0])
leaks = []
CIVN = lambda c: " ".join(w.capitalize() if w not in ("of", "the") else w for w in c.split("_")).replace("Zhu Xis", "Zhu Xi's").replace("Jeanne Darc", "Jeanne d'Arc")


def add(typ, label, rs, p):
    n = len(rs)
    w = sum(r["win"] for r in rs)
    if n < 8 or p <= 0 or p >= 1:
        return
    lost = n * p - w
    z = (w - n * p) / math.sqrt(n * p * (1 - p))
    if abs(lost) >= 2:
        leaks.append([typ, label, n, w, round(p * 100, 1), round(lost, 1), round(z, 2)])


for m in {r["map"] for r in games}:
    add("Map", m, sel(lambda r, m=m: r["map"] == m), base)
for name in NAMES:
    mine = [r for r in games if name in r["mem"]]
    if not mine:
        continue
    pb = sum(r["win"] for r in mine) / len(mine)
    for c in {r["mem"][name] for r in mine}:
        add("Civ", f"{name}|{c}", [r for r in mine if r["mem"][name] == c], pb)


def lineup_label(k):
    m = k.split("+")
    if len(m) == len(NAMES):
        return {3: "All three", 4: "All four"}.get(len(NAMES), "Everyone")
    if len(m) == 1:
        return f"{m[0]} without the squad"
    return " + ".join(n for n in NAMES if n in m)


for k in {"+".join(sorted(r["mem"])) for r in games}:
    add("Lineup", lineup_label(k), sel(lambda r, k=k: "+".join(sorted(r["mem"])) == k), base)
for c in {c for r in games for c in r["oc"]}:
    add("Enemy civ", c, sel(lambda r, c=c: c in r["oc"]), base)
add("Game length", "Games over 30 min", sel(lambda r: (r["dur"] or 0) > 1800), base)
add("Game length", "Games 15–30 min", sel(lambda r: 900 < (r["dur"] or 0) <= 1800), base)
add("Game length", "Games under 15 min", sel(lambda r: r["dur"] and r["dur"] <= 900), base)
core = NAMES[:3]
trio = sel(lambda r: set(r["mem"]) == set(core))
for k in {" / ".join(CIVN(r["mem"][n]) for n in core) for r in trio}:
    add("Team comp", k, [r for r in trio if " / ".join(CIVN(r["mem"][n]) for n in core) == k], base)
leaks.sort(key=lambda x: -x[5])
analysis["leaks"] = leaks

# ---------------------------------------------------------------- win predictor
G = [r for r in games if r["tm"] and r["om"]]
mapc = defaultdict(int)
pcc = defaultdict(int)
ecc = defaultdict(int)
for r in G:
    mapc[r["map"]] += 1
    for p, c in r["mem"].items():
        pcc[f"{p}:{c}"] += 1
    for c in r["oc"]:
        ecc[c] += 1
mapF = sorted(m for m, n in mapc.items() if n >= 15)
civF = sorted(k for k, n in pcc.items() if n >= 15)
enF = sorted(c for c, n in ecc.items() if n >= 40)
feats = ["mmr", "s3", "s4"] + [f"map:{m}" for m in mapF] + [f"civ:{k}" for k in civF] + [f"en:{c}" for c in enF]


def xrow(r):
    v = [1.0, (r["tm"] - r["om"]) / 50, float(r["size"] == 3), float(r["size"] == 4)]
    v += [float(r["map"] == m) for m in mapF]
    v += [float(r["mem"].get(k.split(":")[0]) == k.split(":")[1]) for k in civF]
    v += [r["oc"].count(c) / r["size"] for c in enF]
    return v


X = np.array([xrow(r) for r in G]) if G else np.zeros((0, len(feats) + 1))
y = np.array([r["win"] for r in G], dtype=float)


def fit(Xm, ym, lam):
    w = np.zeros(Xm.shape[1])
    pen = np.full(Xm.shape[1], lam)
    pen[0] = 0
    for _ in range(50):
        p = 1 / (1 + np.exp(-Xm @ w))
        g = Xm.T @ (ym - p) - pen * w
        H = (Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen)
        step = np.linalg.solve(H, g)
        w += step
        if np.max(np.abs(step)) < 1e-8:
            break
    return w


def cv(cols, lam):
    rng = random.Random(7)
    idx = list(range(len(y)))
    rng.shuffle(idx)
    ll = acc = 0.0
    for f in range(5):
        te = set(idx[f::5])
        tr = [i for i in range(len(y)) if i not in te]
        w = fit(X[tr][:, cols], y[tr], lam)
        for i in te:
            p = min(.99, max(.01, 1 / (1 + math.exp(-float(X[i, cols] @ w)))))
            ll -= y[i] * math.log(p) + (1 - y[i]) * math.log(1 - p)
            acc += (p > .5) == bool(y[i])
    return [round(ll / len(y), 4), round(100 * acc / len(y), 1)]


LAM = 30
model = {"n": int(len(y)), "lam": LAM}
if len(y) >= 50:
    allc = list(range(X.shape[1]))
    model["cv"] = {"base": cv([0], 0), "mmr": cv([0, 1, 2, 3], 1), "full": cv(allc, LAM)}
    w = fit(X, y, LAM)
    p = 1 / (1 + np.exp(-X @ w))
    order = np.argsort(p)
    cal = []
    for q in range(5):
        sl_ = order[int(q * len(p) / 5):int((q + 1) * len(p) / 5)]
        cal.append([round(float(p[sl_].mean()) * 100, 1), round(float(y[sl_].mean()) * 100, 1), int(len(sl_))])
    model["cal"] = cal
    model["coef"] = {"intercept": round(float(w[0]), 4), **{f: round(float(w[i + 1]), 4) for i, f in enumerate(feats)}}
    recent = [r["tm"] for r in games if r["tm"]][-20:]
    model["recentTeamMmr"] = round(sum(recent) / len(recent)) if recent else None
analysis["model"] = model

# ---------------------------------------------------------------- per-game detail
# Each game's AoE4World summary is fetched once and reduced to a few numbers per player,
# cached in data/game_metrics.json so later runs only fetch new games.
M_KEYS = ["feudal", "castle", "imperial", "v5", "v10", "v15", "v20", "r10", "r15", "g10", "g15", "m10", "m15", "apm", "kd", "vlost", "kills"]
CURVE_MIN = 25
CACHE_V = 3          # bump when reduce_player stores new fields; old entries are re-fetched
DEATH_MIN = 40       # villager deaths are bucketed by minute, last bucket = 40+
cache_fn = os.path.join(ROOT, "data", "game_metrics.json")
cache = json.load(open(cache_fn)) if os.path.exists(cache_fn) else {}
for _c in cache.values():          # older cache entries have fewer stats; pad until they are re-fetched
    for _p in (_c.get("p") or {}).values():
        _p["m"] = (_p.get("m") or []) + [None] * (len(M_KEYS) - len(_p.get("m") or []))


def reduce_player(p, dur):
    res = p.get("resources") or {}
    ts = res.get("timestamps") or []

    def at(key, t):
        arr = res.get(key) or []
        if not ts or not arr or t > (dur or 0):
            return None
        i = min(len(arr) - 1, max(0, sum(1 for x in ts if x <= t) - 1))
        return arr[i]

    def total(keys, t):
        v = [at(k, t) for k in keys]
        return None if any(x is None for x in v) else round(sum(v))

    vil = [b for b in (p.get("buildOrder") or []) if b.get("type") == "Unit" and re.search(r"/units/villager$", b.get("icon") or "")]
    fin = sorted(x for b in vil for x in (b.get("finished") or []))
    des = sorted(x for b in vil for x in (b.get("destroyed") or []))

    def vils(t):
        if not fin or t > (dur or 0):
            return None
        return sum(1 for x in fin if x <= t) - sum(1 for x in des if x <= t)

    acts = p.get("actions") or {}
    age = lambda k: (acts.get(k) or [None])[0]
    st = p.get("_stats") or {}
    rate = ["foodPerMin", "goldPerMin", "woodPerMin", "stonePerMin"]
    got = ["foodGathered", "goldGathered", "woodGathered", "stoneGathered"]
    m = {"feudal": age("feudalAge"), "castle": age("castleAge"), "imperial": age("imperialAge"),
         "v5": vils(300), "v10": vils(600), "v15": vils(900), "v20": vils(1200),
         "r10": total(rate, 600), "r15": total(rate, 900), "g10": total(got, 600), "g15": total(got, 900),
         "m10": at("military", 600), "m15": at("military", 900), "apm": p.get("apm"),
         "kd": round(st["sqkill"] / max(1, st["sqlost"]), 2) if "sqkill" in st and "sqlost" in st else None,
         "vlost": len(des) if fin else None, "kills": st.get("sqkill")}
    hist = [0] * (DEATH_MIN + 1)
    for x in des:
        hist[min(DEATH_MIN, int(x // 60))] += 1
    return {"m": [m[k] for k in M_KEYS], "civ": p.get("civilization"), "vd": hist if fin else None,
            "cv": [vils(60 * k) for k in range(CURVE_MIN + 1)],
            "cr": [total(rate, 60 * k) for k in range(CURVE_MIN + 1)],
            "team": p.get("team"), "res": p.get("result")}


fetched = 0
MAX_FETCH = int(os.environ.get("MAX_SUMMARY_FETCH", "900"))
BUDGET = float(os.environ.get("SUMMARY_BUDGET_SEC", "1500"))   # stop fetching after ~25 min; the next run continues
t_start = time.time()
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
missing, failed = 0, 0
for r in reversed(games):          # newest first, so recent games are always covered
    c = cache.get(str(r["id"]))
    fresh = c and (c.get("v") == CACHE_V or (c.get("missing") and now - r["t"] > timedelta(days=3)))
    if fresh or fetched >= MAX_FETCH:
        continue
    if time.time() - t_start > BUDGET:
        print("summary time budget reached; continuing next run")
        break
    try:
        s = get(f"/players/{r['pid']}/games/{r['id']}/summary?camelize=true", base="https://aoe4world.com", tries=2, timeout=20)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            cache[str(r["id"])] = {"missing": True, "v": CACHE_V}
            missing += 1
        else:
            failed += 1
        continue
    except Exception:
        failed += 1
        continue
    fetched += 1
    if fetched % 50 == 0:
        print(f"  {fetched} summaries fetched ({time.time() - t_start:.0f}s)", flush=True)
    dur = s.get("duration") or r["dur"]
    cache[str(r["id"])] = {"v": CACHE_V, "wr": s.get("winReason"), "p": {str(p["profileId"]): reduce_player(p, dur) for p in s.get("players", [])}}
    if fetched % 50 == 0:
        with open(cache_fn, "w") as f:
            json.dump(cache, f, separators=(",", ":"))
    if not FIXTURE:
        time.sleep(0.5)
print(f"summaries: fetched {fetched} new, {missing} not available, {failed} failed, {len(cache)} in cache")


def med(v):
    v = [x for x in v if x is not None]
    return round(statistics.median(v), 1) if v else None


ID_BY = {v: k for k, v in BY_ID.items()}
details = {"keys": M_KEYS, "coverage": [sum(1 for r in games if str(r["id"]) in cache and not cache[str(r["id"])].get("missing")), len(games)], "players": {}}
for name in NAMES:
    pid = str(ID_BY[name])
    rows = []          # (date, win, metrics, opp-average metrics, curves, opp curves)
    for r in games:
        c = cache.get(str(r["id"]))
        if not c or c.get("missing") or pid not in c["p"]:
            continue
        me = c["p"][pid]
        opp = [v for k, v in c["p"].items() if v.get("team") is not None and v.get("team") != me.get("team")]
        if not opp:
            continue
        oavg = [med([o["m"][i] for o in opp]) for i in range(len(M_KEYS))]
        rows.append((r["t"].strftime("%Y-%m-%d"), r["win"], me["m"], oavg, me, opp))
    if len(rows) < 10:
        continue
    W = [x for x in rows if x[1]]
    L = [x for x in rows if not x[1]]
    table = []
    for i, k in enumerate(M_KEYS):
        mw, ml, mo = med([x[2][i] for x in W]), med([x[2][i] for x in L]), med([x[3][i] for x in rows])
        allv = [x[2][i] for x in rows if x[2][i] is not None]
        if len(allv) < 10:
            continue
        q = statistics.quantiles(allv, n=4) if len(allv) >= 4 else [0, 0, 0]
        iqr = (q[2] - q[0]) or 1
        table.append({"k": k, "win": mw, "loss": ml, "opp": mo, "nW": sum(1 for x in W if x[2][i] is not None),
                      "nL": sum(1 for x in L if x[2][i] is not None), "effect": round(((mw or 0) - (ml or 0)) / iqr, 2) if mw is not None and ml is not None else 0})
    curve = lambda sub, key: [med([x[4][key][m] for x in sub]) for m in range(CURVE_MIN + 1)]
    ocurve = lambda key: [med([o[key][m] for x in rows for o in x[5]]) for m in range(CURVE_MIN + 1)]
    blocks = []
    for b in range(0, len(rows), 25):
        chunk = rows[b:b + 25]
        if len(chunk) < 10:
            continue
        idx = {k: i for i, k in enumerate(M_KEYS)}
        blocks.append([chunk[-1][0], len(chunk), sum(x[1] for x in chunk)] + [med([x[2][idx[k]] for x in chunk]) for k in ("feudal", "castle", "v10", "r10", "apm")])
    details["players"][name] = {
        "n": len(rows), "nW": len(W), "nL": len(L), "table": table,
        "vil": {"win": curve(W, "cv"), "loss": curve(L, "cv"), "opp": ocurve("cv")},
        "rate": {"win": curve(W, "cr"), "loss": curve(L, "cr"), "opp": ocurve("cr")},
        "ages": [[x[1], x[2][0], x[2][1]] for x in rows if x[2][0] is not None],
        "trend": blocks}
    P_ = details["players"][name]
    # 1. raid timeline: average villager deaths per game, by minute, in wins and losses
    def deaths(sub):
        hs = [x[4]["vd"] for x in sub if x[4].get("vd")]
        return [round(sum(h[m] for h in hs) / len(hs), 2) for m in range(DEATH_MIN + 1)] if hs else None, len(hs)
    dw, ndw = deaths(W)
    dl, ndl = deaths(L)
    P_["raid"] = {"win": dw, "loss": dl, "nW": ndw, "nL": ndl}
    # 2. castle race: my Castle time vs the enemy team's first Castle, per game
    race = []
    for x in rows:
        mine = x[2][1]
        enemy = [o["m"][1] for o in x[5] if o["m"][1] is not None]
        race.append([x[1], mine, min(enemy) if enemy else None])
    P_["race"] = race

# squad-level views (games with summaries)
SQ = {str(ID_BY[n]): n for n in NAMES}
# 3. team economy split: each player's gather-rate curve in games with all three, wins vs losses
trio_rows = []
for r in games:
    c = cache.get(str(r["id"]))
    if not c or c.get("missing") or len(r["mem"]) < len(NAMES):
        continue
    if all(str(ID_BY[n]) in c["p"] for n in NAMES):
        trio_rows.append((r["win"], {n: c["p"][str(ID_BY[n])] for n in NAMES}))
econ = {"n": len(trio_rows), "nW": sum(1 for w, _ in trio_rows if w)}
for lab, sub in (("win", [x for x in trio_rows if x[0]]), ("loss", [x for x in trio_rows if not x[0]])):
    econ[lab] = {n: [med([x[1][n]["cr"][m] for x in sub]) for m in range(CURVE_MIN + 1)] for n in NAMES}
    econ[lab + "Share15"] = {}
    for n in NAMES:
        shares = []
        for _, pp in sub:
            tot = [pp[k]["cr"][15] for k in NAMES]
            if all(v is not None for v in tot) and sum(tot) > 0:
                shares.append(pp[n]["cr"][15] / sum(tot) * 100)
        econ[lab + "Share15"][n] = med(shares)
details["econ"] = econ
# 4. matchup by enemy civ: squad player-games pooled, with the enemy civ's own numbers
mu = defaultdict(lambda: {"games": {}, "r10": [], "kd": [], "er10": [], "ekd": []})
for r in games:
    c = cache.get(str(r["id"]))
    if not c or c.get("missing"):
        continue
    for pid, me in c["p"].items():
        if pid not in SQ or not me.get("civ"):
            continue
        for o in c["p"].values():
            if o.get("team") == me.get("team") or not o.get("civ"):
                continue
            e = mu[o["civ"]]
            e["games"][r["id"]] = r["win"]          # each game counted once per enemy civ
            e["r10"].append(me["m"][M_KEYS.index("r10")])
            e["kd"].append(me["m"][M_KEYS.index("kd")])
            e["er10"].append(o["m"][M_KEYS.index("r10")])
            e["ekd"].append(o["m"][M_KEYS.index("kd")])
details["matchup"] = sorted([[c, len(e["games"]), sum(e["games"].values()), med(e["r10"]), med(e["er10"]), med(e["kd"]), med(e["ekd"])]
                             for c, e in mu.items() if len(e["games"]) >= 12], key=lambda x: -x[1])
# 5. recent form: rolling 20-game win rate and the player's MMR, every game (all games, not only summaries)
form = {}
for name in NAMES:
    a = sorted(per_player[name], key=lambda r: r["t"])
    pts = []
    for i in range(19, len(a)):
        win20 = sum(x["win"] for x in a[i - 19:i + 1])
        pts.append([a[i]["t"].strftime("%Y-%m-%d"), round(win20 * 5, 1), a[i]["mmr"]])
    form[name] = pts[::2] + ([pts[-1]] if pts and len(pts) % 2 == 0 else [])
details["form"] = form

# 6. head to head over time: each player's quarterly median of key stats
def quarter(d):
    return f"{d.year} Q{(d.month - 1) // 3 + 1}"


OT_KEYS = ["r10", "r15", "v10", "v15", "m15", "feudal", "castle", "kills", "kd"]
qrows = defaultdict(lambda: defaultdict(list))
for r in games:
    c = cache.get(str(r["id"]))
    if not c or c.get("missing"):
        continue
    for name in NAMES:
        me = c["p"].get(str(ID_BY[name]))
        if me:
            qrows[quarter(r["t"])][name].append(me["m"])
qs = sorted(qrows, key=lambda q: (int(q[:4]), int(q[-1])))
details["overTime"] = {
    "quarters": qs,
    "n": {n: [len(qrows[q][n]) for q in qs] for n in NAMES},
    "m": {k: {n: [med([m[M_KEYS.index(k)] for m in qrows[q][n]]) if len(qrows[q][n]) >= 5 else None for q in qs] for n in NAMES} for k in OT_KEYS},
}

# ---------------------------------------------------------------- write
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
with open(cache_fn, "w") as f:
    json.dump(cache, f, separators=(",", ":"))
for fn, obj in (("summary.json", summary), ("analysis.json", analysis), ("details.json", details)):
    with open(os.path.join(ROOT, "data", fn), "w") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
print(f"{len(games)} unique ranked team games; {len(by_sess)} sessions; model on {model['n']} games")
