"""Nightly refresh: pull every ranked team game for the squad from AoE4World,
then write data/summary.json (per-player stats) and data/analysis.json
(leaks, tilt check, win-predictor model) for the web app.

Usage: python scripts/refresh.py [--fixture DIR]
  --fixture DIR  read saved API responses from DIR instead of the network (for testing)
"""
import json, math, os, random, re, statistics, sys, time, urllib.request
import collections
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
        "total": wl(a), "last10": wl(a[:10]), "seq10": "".join("W" if r["win"] else "L" for r in reversed(a[:10])), "last20": wl(a[:20]), "last50": wl(a[:50]),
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
summary = {"pulled_at": now.astimezone(TZ).strftime("%Y-%m-%d"), "pulled_ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "profiles": profiles, "players": players,
           "squad": {"uniqueGames": len(games), "lineups": [l for l in lineups if l[1] >= 10], "h2h": 0, "duoCivPairs": []}}
# game length by month: average minutes in wins and in losses, per team size (a month needs 3+ games of that result)
_len = defaultdict(lambda: ([], []))
for r in games:
    if r["dur"]:
        _len[f'{r["kind"]}|{r["t"].strftime("%Y-%m")}'][0 if r["win"] else 1].append(r["dur"] / 60)
summary["squad"]["len"] = {k: [round(sum(w) / len(w), 1) if len(w) >= 3 else None, len(w),
                                round(sum(l) / len(l), 1) if len(l) >= 3 else None, len(l)] for k, (w, l) in sorted(_len.items())}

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
RES_KEYS = ("food", "wood", "gold")
CACHE_V = 11         # bump when reduce_player stores new fields; old entries are re-fetched (v4: build orders, v5: landmark ages, v6: army curve, v7: squad upgrades and buildings, v8: squad per-resource gather curves, v9: units made by 20 min, v10: buildings by 15 min and second build time, v11: second build time across all entries of a building)
DEATH_MIN = 40       # villager deaths are bucketed by minute, last bucket = 40+
cache_fn = os.path.join(ROOT, "data", "game_metrics.json")
cache = json.load(open(cache_fn)) if os.path.exists(cache_fn) else {}
for _c in cache.values():          # older cache entries have fewer stats; pad until they are re-fetched
    for _p in (_c.get("p") or {}).values():
        _p["m"] = (_p.get("m") or []) + [None] * (len(M_KEYS) - len(_p.get("m") or []))


CIV_SFX = re.compile(r"_(eng|fre|hre|rus|mon|chi|abb|del|ott|mal|jpn|jap|byz|ayy|zxl|dra|lan|tem|sen|tug|gol|mac|kt|hol)$")
NOT_ARMY = re.compile(r"^(villager|scout|trader|trade_cart|fishing_boat|fishing|transport_ship|transport|merchant|cattle|pilgrim|king|khan|jeanne.*|daimyo.*)$")
UNIT_CLASS = [("Religious", r"monk|imam|prelate|shaman|scholar|dervish|abbot|priest"),
              ("Navy", r"galley|hulk|junk|dhow|baghlah|carrack|ship|boat|demolition|xebec|lodya|caravel"),
              ("Siege", r"ram|mangonel|springald|trebuchet|bombard|culverin|ribauldequin|nest_of_bees|(?<!hand)cannon|siege_tower|organ|hwacha|ozutsu"),
              ("Cavalry", r"horse|knight|lancer|cavalry|keshik|mangudai|camel|ghulam|sofa|cataphract|elephant|gendarme|sipahi|mounted|rider|hobelar|kipchak|tower_elephant"),
              ("Ranged", r"archer|longbow|crossbow|arbaletrier|handcannon|janissary|zhuge|yumi|musofadi|streltsy|gunner|javelin|chu_ko_nu"),
              ("Infantry", r"spear|pike|man_?at_?arms|manatarms|landsknecht|ghazi|samurai|ashigaru|varangian|limitanei|templar|axe|warrior|sword|militia")]


def unit_name(icon):
    n = (icon or "").rsplit("/", 1)[-1].lower()
    n = re.sub(r"(_\d+)+$", "", n)
    n = CIV_SFX.sub("", n)
    return re.sub(r"(_\d+)+$", "", n)


def unit_class(name):
    for c, rx in UNIT_CLASS:
        if re.search(rx, name):
            return c
    return "Other"


LANDMARK_RE = re.compile(r"building[-_]+(?:wonder|landmark)_(?:age\d_)?(.+)$")


SKIP_BLD = re.compile(r"(house|palisade|wall|gate|tower|outpost|farm_enclosure|keep|wonder|landmark)")


def reduce_bo(p, ages=(), full=False):
    """Build order reduced to {unit: [made by 8 min, by 10, by 15, total, first time, by 20]} and landmarks [[age, name, time]].
    Landmark icons don't name the age reliably, so a landmark finished within 20 s of an age-up is that age's
    landmark (1 Feudal, 2 Castle, 3 Imperial); any other landmark gets age 0."""
    units, lms, ups, bld, bts = {}, [], {}, {}, {}
    for b in p.get("buildOrder") or []:
        icon = b.get("icon") or ""
        typ = (b.get("type") or "").lower()
        if full and typ in ("upgrade", "technology", "research"):
            # squad players only: when each upgrade finished (first time)
            ts = sorted((b.get("finished") or []) + (b.get("constructed") or []))
            if ts:
                n = unit_name(icon)
                ups[n] = min(ts[0], ups.get(n, ts[0]))
            continue
        if full and typ == "building" and not LANDMARK_RE.search(icon.rsplit("/", 1)[-1]):
            n = unit_name(icon)
            ts = sorted((b.get("constructed") or []) + (b.get("finished") or []))
            if ts and not SKIP_BLD.search(n):
                u = bld.setdefault(n, [0, 0, 0, None, 0, None])  # built by 5, 8, 10 min, first time, by 15 min, second time
                for i, lim in ((0, 300), (1, 480), (2, 600), (4, 900)):
                    u[i] += sum(1 for x in ts if x <= lim)
                u[3] = ts[0] if u[3] is None else min(u[3], ts[0])
                bts.setdefault(n, []).extend(ts)   # one building can have several entries (e.g. the starting town centre)
            continue
        if b.get("type") == "Unit":
            n = unit_name(icon)
            if NOT_ARMY.match(n):
                continue
            ts = sorted((b.get("finished") or []) + (b.get("constructed") or []))
            if not ts:
                continue
            u = units.setdefault(n, [0, 0, 0, 0, None, 0])
            for i, lim in ((0, 480), (1, 600), (2, 900), (5, 1200)):
                u[i] += sum(1 for x in ts if x <= lim)
            u[3] += len(ts)
            u[4] = ts[0] if u[4] is None else min(u[4], ts[0])
        elif b.get("type") == "Building":
            m = LANDMARK_RE.search(icon.rsplit("/", 1)[-1])
            ts = (b.get("constructed") or []) + (b.get("finished") or [])
            if m and ts:
                t = min(ts)
                age = next((i + 1 for i, a in enumerate(ages) if a is not None and abs(a - t) <= 20), 0)
                lms.append([age, CIV_SFX.sub("", m.group(1)), t])
    for n, ts in bts.items():
        ts.sort()
        bld[n][5] = ts[1] if len(ts) > 1 else None
    out = {"u": units, "lm": sorted(lms, key=lambda x: x[2])}
    if full:
        out["up"], out["bd"] = ups, bld
    return out


def reduce_player(p, dur, full=False):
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
    out = {"m": [m[k] for k in M_KEYS], "civ": p.get("civilization"), "vd": hist if fin else None,
            "cv": [vils(60 * k) for k in range(CURVE_MIN + 1)],
            "cr": [total(rate, 60 * k) for k in range(CURVE_MIN + 1)],
            "cm": [at("military", 60 * k) for k in range(CURVE_MIN + 1)],
            "team": p.get("team"), "res": p.get("result"), "bo": reduce_bo(p, (age("feudalAge"), age("castleAge"), age("imperialAge")), full)}
    if full:   # squad players only: gather rate per resource (stone left out), for the squad deep dive
        out["rr"] = {r: [at(r + "PerMin", 60 * k) for k in range(CURVE_MIN + 1)] for r in RES_KEYS}
    return out


SQUAD_IDS = {str(i) for i in BY_ID}
fetched = 0
MAX_FETCH = int(os.environ.get("MAX_SUMMARY_FETCH", "900"))
BUDGET = float(os.environ.get("SUMMARY_BUDGET_SEC", "1500"))   # stop fetching after ~25 min; the next run continues
t_start = time.time()
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
missing, failed = 0, 0
for r in reversed(games):          # newest first, so recent games are always covered
    c = cache.get(str(r["id"]))
    # a summary that wasn't there yet is retried every run for 3 days (AoE4World often posts it late)
    fresh = c and ((c.get("missing") and now - r["t"] > timedelta(days=3)) or (not c.get("missing") and c.get("v") == CACHE_V))
    if fresh or fetched >= MAX_FETCH:
        continue
    if time.time() - t_start > BUDGET:
        print("summary time budget reached; continuing next run")
        break
    try:
        s = get(f"/players/{r['pid']}/games/{r['id']}/summary?camelize=true", base="https://aoe4world.com", tries=2, timeout=20)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            if c and c.get("p"):           # summary gone since we cached it: keep the old numbers, stop retrying
                c["v"] = CACHE_V
            else:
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
    cache[str(r["id"])] = {"v": CACHE_V, "wr": s.get("winReason"), "p": {str(p["profileId"]): reduce_player(p, dur, str(p["profileId"]) in SQUAD_IDS) for p in s.get("players", [])}}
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
# per-resource gather curves, wins and losses together (only games re-fetched since the curves were added)
res_rows = [pp for _, pp in trio_rows if all("rr" in pp[n] for n in NAMES)]
econ["nRes"] = len(res_rows)
econ["res"] = {r: {n: [med([pp[n]["rr"][r][m] for pp in res_rows]) for m in range(CURVE_MIN + 1)] for n in NAMES} for r in RES_KEYS}
tot_ = lambda v: None if None in v else sum(v)   # per game food + wood + gold, then the median across games
econ["res"]["total"] = {n: [med([tot_([pp[n]["rr"][r][m] for r in RES_KEYS]) for pp in res_rows]) for m in range(CURVE_MIN + 1)] for n in NAMES}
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


OT_KEYS = ["r15", "v15", "kills", "vlost", "kd", "feudal"]
OT_FROM = 2024   # quarters before this year are left out of the head to head charts
qrows = defaultdict(lambda: defaultdict(list))
for r in games:
    c = cache.get(str(r["id"]))
    if not c or c.get("missing"):
        continue
    for name in NAMES:
        me = c["p"].get(str(ID_BY[name]))
        if me:
            qrows[quarter(r["t"])][name].append(me["m"])
qs = sorted((q for q in qrows if int(q[:4]) >= OT_FROM), key=lambda q: (int(q[:4]), int(q[-1])))


def qmed(rows, k):   # median of the games that have this stat, 5+ needed
    v = [m[M_KEYS.index(k)] for m in rows if m[M_KEYS.index(k)] is not None]
    return med(v) if len(v) >= 5 else None


details["overTime"] = {
    "quarters": qs,
    "n": {n: [len(qrows[q][n]) for q in qs] for n in NAMES},
    "m": {k: {n: [qmed(qrows[q][n], k) for q in qs] for n in NAMES} for k in OT_KEYS},
}

# ---------------------------------------------------------------- tracked targets ("what to work on")
# Each player gets up to two early-game stats to work on. A target is chosen once, from the data
# (the better of the player's own median in wins and the opponents' median, rounded toward better),
# then saved in data/targets.json so it stays put and progress can be tracked. Edit or delete
# entries in that file to change them; a target counts as hit when the median of the last
# 10 games since it was set reaches it, and the next refresh then adds a new one.
IDX = {k: i for i, k in enumerate(M_KEYS)}
FOCUS_KEYS = {"feudal": (-1, 5), "castle": (-1, 5), "v10": (1, 1), "v15": (1, 1), "r10": (1, 50), "r15": (1, 50), "m15": (1, 25)}
RECENT = 20
targets_fn = os.path.join(ROOT, "data", "targets.json")
targets = json.load(open(targets_fn)) if os.path.exists(targets_fn) else {}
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
            if len(pv) >= 10 and (med(pv[-10:]) - t["target"]) * t["dir"] >= 0:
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
        out.append({**t, "now": KST[name][k]["now"] if KST[name][k] else None, "nSince": len(pv),
                    "sinceMed": med([v for _, v in pv]), "blocks": blocks, "last": None})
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

# ---------------------------------------------------------------- openings and army composition
ARMY = ("Infantry", "Ranged", "Cavalry", "Siege", "Other")
CLASSES = ("Infantry", "Ranged", "Cavalry", "Siege", "Navy", "Religious", "Other")


def opening(bo):
    """Label from what was made in the opening: no army by 8 min, else the top one or two units by 10 min."""
    u = {n: v for n, v in bo["u"].items() if unit_class(n) in ARMY + ("Navy",)}
    if not any(v[0] for v in u.values()):
        return "boom"
    ten = sorted(((v[1], -(v[4] or 0), n) for n, v in u.items() if v[1]), reverse=True)
    top = [ten[0][2]] + ([ten[1][2]] if len(ten) > 1 and ten[1][0] >= .4 * ten[0][0] else [])
    return "+".join(sorted(top))


def first_mil(bo):
    v = [x[4] for n, x in bo["u"].items() if unit_class(n) in ARMY + ("Navy",) and x[4] is not None]
    return min(v) if v else None


def cls_counts(bos, i):
    m = dict.fromkeys(CLASSES, 0)
    for bo in bos:
        for n, v in bo["u"].items():
            m[unit_class(n)] += v[i]
    return m


def shares(m):
    t = sum(m.values())
    return {k: round(100 * v / t, 1) for k, v in m.items() if v} if t else {}


MIN_OPEN = 5
LAND4 = ("Infantry", "Ranged", "Cavalry", "Siege")
details["openings"] = {}
for name in NAMES:
    a = [x for x in summ[name] if x[1].get("bo")]
    if len(a) < 10:
        continue
    grp = defaultdict(list)
    for x in a:
        grp[opening(x[1]["bo"])].append(x)
    rows, other = [], [0, 0]
    for lab, xs in sorted(grp.items(), key=lambda kv: -len(kv[1])):
        n, w = len(xs), sum(x[0]["win"] for x in xs)
        if n >= MIN_OPEN:
            rows.append([lab, n, w, med([mval(x, "feudal") for x in xs]), med([first_mil(x[1]["bo"]) for x in xs])])
        else:
            other[0] += n
            other[1] += w
    lm = defaultdict(list)
    for x in a:
        for age, nm, _ in x[1]["bo"]["lm"]:
            lm[(x[1].get("civ"), age, nm)].append(x[0]["win"])
    lms = sorted([[c, age, nm, len(v), sum(v)] for (c, age, nm), v in lm.items() if len(v) >= MIN_OPEN and c], key=lambda r: (r[0], r[1], -r[3]))
    W_, L_ = [x for x in a if x[0]["win"]], [x for x in a if not x[0]["win"]]
    long_ = lambda xs: [x[1]["bo"] for x in xs if (x[0]["dur"] or 0) > 900]
    mix = {"win15": shares(cls_counts(long_(W_), 2)), "loss15": shares(cls_counts(long_(L_), 2)),
           "win": shares(cls_counts([x[1]["bo"] for x in W_], 3)), "loss": shares(cls_counts([x[1]["bo"] for x in L_], 3)),
           "nW15": len(long_(W_)), "nL15": len(long_(L_))}
    tot = defaultdict(lambda: [0, 0, 0, 0])          # unit -> [made in wins, in losses, wins with it, losses with it]
    for xs, j in ((W_, 0), (L_, 1)):
        for x in xs:
            for n, v in x[1]["bo"]["u"].items():
                tot[n][j] += v[3]
                tot[n][2 + j] += 1
    units = sorted([[n, unit_class(n), round(v[0] / max(1, len(W_)), 1), round(v[1] / max(1, len(L_)), 1),
                     round(100 * v[2] / max(1, len(W_))), round(100 * v[3] / max(1, len(L_)))] for n, v in tot.items()],
                   key=lambda r: -(r[2] * len(W_) + r[3] * len(L_)))[:12]
    # units made by 20 min, in games longer than 20 min (cache v9+ only): the build-up at 8/10/15/20 min
    g20 = lambda xs: [x[1]["bo"] for x in xs if (x[0]["dur"] or 0) > 1200 and all(len(v) >= 6 for v in x[1]["bo"]["u"].values())]
    W20, L20 = g20(W_), g20(L_)
    avg = lambda bos, f: round(sum(f(bo) for bo in bos) / len(bos), 1) if bos else None
    land = lambda bo, i: sum(v[i] for n, v in bo["u"].items() if unit_class(n) in LAND4)
    u20 = {"nW": len(W20), "nL": len(L20),
           "curve": {"t": [8, 10, 15, 20], "win": [avg(W20, lambda bo: land(bo, i)) for i in (0, 1, 2, 5)],
                     "loss": [avg(L20, lambda bo: land(bo, i)) for i in (0, 1, 2, 5)]}}
    details["openings"][name] = {"n": len(a), "nW": len(W_), "nL": len(L_), "rows": rows, "other": other, "lm": lms, "mix": mix, "units": units, "u20": u20}

# buildings by 15 min, wins vs losses (games longer than 15 min, cache v10+ only). Drop-off and farming buildings
# (camps, mills, farms) are left out. Every game starts with one town center, so "extra" town centers are the rest.
TC_NAMES = ("town_center", "town_centre_capitol")
PROD = ("barracks", "archery_range", "stable", "siege_workshop", "military_school")
BLD_ROWS = [("Economy", "Extra town centers", None), ("Economy", "Markets", ("market",)), ("Economy", "Docks", ("dock",)),
            ("Production", "Military production", PROD), ("Production", "Barracks", ("barracks",)), ("Production", "Archery ranges", ("archery_range",)),
            ("Production", "Stables", ("stable",)), ("Production", "Siege workshops", ("siege_workshop",)),
            ("Military", "Blacksmiths", ("blacksmith",)), ("Military", "Universities", ("university",)),
            ("Military", "Religious buildings", ("monastery", "mosque", "shinto_shrine"))]
ORDER_NAMES = ("market", "dock", "blacksmith", "university", "monastery") + PROD


def bld15(bd, names):
    if names is None:
        return max(0, sum((bd.get(n) or [0] * 6)[4] for n in TC_NAMES) - 1)
    return sum((bd.get(n) or [0] * 6)[4] for n in names)


def tc2_time(bd):
    t = [(bd.get(n) or [None] * 6)[5] for n in TC_NAMES]
    t = [x for x in t if x is not None]
    return min(t) if t else None


details["buildings"] = {}
for name in NAMES:
    bw, bl = [], []
    for x in summ[name]:
        row, pc = x[0], x[1]
        bd = (pc.get("bo") or {}).get("bd")
        if (row["dur"] or 0) <= 900 or bd is None or any(len(v) < 6 for v in bd.values()):
            continue
        (bw if row["win"] else bl).append(bd)
    if len(bw) < 5 or len(bl) < 5:
        continue
    rows = []
    for grp, lab, names in BLD_ROWS:
        vw, vl = [bld15(b, names) for b in bw], [bld15(b, names) for b in bl]
        if not any(vw) and not any(vl):
            continue
        rows.append([grp, lab, round(sum(vw) / len(vw), 2), round(sum(vl) / len(vl), 2),
                     round(100 * sum(1 for v in vw if v) / len(vw)), round(100 * sum(1 for v in vl if v) / len(vl))])
    # build order: when each key building first went up (extra town centre: the second one), for buildings
    # up by 15 min in at least 40% of wins or losses; [name, median time in wins, in losses, % of wins, % of losses]
    def first15(b, n):
        if n == "town_center":
            return (lambda t: t if t is not None and t <= 900 else None)(tc2_time(b))
        t = (b.get(n) or [None] * 6)[3]
        return t if t is not None and t <= 900 else None
    order = []
    for n in ("town_center",) + ORDER_NAMES:
        tw, tl = [first15(b, n) for b in bw], [first15(b, n) for b in bl]
        pw, pl = 100 * sum(t is not None for t in tw) / len(bw), 100 * sum(t is not None for t in tl) / len(bl)
        if max(pw, pl) >= 40:
            order.append(["extra_town_center" if n == "town_center" else n, med(tw), med(tl), round(pw), round(pl)])
    order.sort(key=lambda r: r[1] if r[1] is not None else r[2])
    tcw = [b for b in bw if bld15(b, None)]
    tcl = [b for b in bl if bld15(b, None)]
    details["buildings"][name] = {"nW": len(bw), "nL": len(bl), "rows": rows, "order": order,
                                  "tc": [len(tcw) + len(tcl), len(tcw), len(bw) + len(bl) - len(tcw) - len(tcl), len(bw) - len(tcw),
                                         med([tc2_time(b) for b in tcw + tcl])]}

# enemy armies: what the teams that beat us build
em = {"win": [], "loss": []}
dom = defaultdict(lambda: [0, 0])
eunits = defaultdict(lambda: [0, 0])
for r in games:
    c = cache.get(str(r["id"]))
    if not c or c.get("missing"):
        continue
    mine = [v for k, v in c["p"].items() if k in SQ]
    if not mine:
        continue
    enemy = [v for v in c["p"].values() if v.get("team") is not None and v.get("team") != mine[0].get("team") and v.get("bo")]
    if not enemy:
        continue
    lab = "win" if r["win"] else "loss"
    em[lab].append(enemy)
    for e in enemy:
        for n, v in e["bo"]["u"].items():
            eunits[n][0 if r["win"] else 1] += v[3]
    if (r["dur"] or 0) > 900:
        m = cls_counts([e["bo"] for e in enemy], 2)
        army = {k: m[k] for k in ARMY}
        if sum(army.values()):
            top = max(army, key=army.get)
            dom[top][0] += 1
            dom[top][1] += r["win"]
nEW, nEL = len(em["win"]), len(em["loss"])
details["enemyMix"] = {
    "nW": nEW, "nL": nEL,
    "win15": shares(cls_counts([e["bo"] for t in em["win"] for e in t], 2)), "loss15": shares(cls_counts([e["bo"] for t in em["loss"] for e in t], 2)),
    "byDom": sorted([[k, n, w] for k, (n, w) in dom.items() if n >= MIN_OPEN], key=lambda x: -x[1]),
    "units": sorted([[n, unit_class(n), round(v[0] / max(1, nEW), 1), round(v[1] / max(1, nEL), 1)] for n, v in eunits.items()],
                    key=lambda x: -(x[2] * nEW + x[3] * nEL))[:12]}

# ---------------------------------------------------------------- matchup insights: what good looks like on each map
# For each map and player: benchmarks (median in wins on that map, or all maps when there are too few),
# win rate when each mark is hit or missed, win rate by number of marks hit, civs and openings on the map.
WINDOWS = (10, 15, 20)


def vlost_by(me, t):
    """Villagers this player lost in the first t minutes."""
    h = me.get("vd")
    return sum(h[:t]) if h else None


def army_at(me, t):
    """Military score at minute t (per-minute curve; older cache entries only have 10 and 15)."""
    cm = me.get("cm")
    if cm and t < len(cm):
        return cm[t]
    return me["m"][IDX["m10"]] if t == 10 else me["m"][IDX["m15"]] if t == 15 else None


def curve_at(me, key, t):
    c = me.get(key)
    return c[t] if c and t < len(c) else None


def team_split(x):
    c = cache.get(str(x[0]["id"])) or {}
    team = x[1].get("team")
    ps = list((c.get("p") or {}).values())
    return [v for v in ps if v.get("team") == team], [v for v in ps if v.get("team") is not None and v.get("team") != team]


def team_diff(x, f):
    """Enemy-minus-us (villagers lost) or us-minus-enemy (army) for the whole team; None if any player lacks data."""
    ours, theirs = team_split(x)
    a, b = [f(v) for v in ours], [f(v) for v in theirs]
    if not a or not b or None in a or None in b:
        return None
    return sum(a) - sum(b)


def marks_for(t):
    """(key, direction, getter on a game row, getter on an opponent, team-level?) for one time window."""
    age = "feudal" if t == 10 else "castle"
    return [(age, -1, lambda x: mval(x, age), lambda o: o["m"][IDX[age]], False),
            (f"v{t}", 1, lambda x: curve_at(x[1], "cv", t), lambda o: curve_at(o, "cv", t), False),
            (f"r{t}", 1, lambda x: curve_at(x[1], "cr", t), lambda o: curve_at(o, "cr", t), False),
            (f"m{t}", 1, lambda x: army_at(x[1], t), lambda o: army_at(o, t), False),
            (f"vl{t}", -1, lambda x: vlost_by(x[1], t), lambda o: vlost_by(o, t), False),
            (f"trade{t}", 1, lambda x: (lambda d: -d if d is not None else None)(team_diff(x, lambda v: vlost_by(v, t))), None, True),
            (f"army{t}", 1, lambda x: team_diff(x, lambda v: army_at(v, t)), None, True)]


BUCKETS = [("0-2", 0, 2), ("3-4", 3, 4), ("5-7", 5, 7)]
MIN_MAP_W = 8        # wins with a summary on the map needed to set a map-specific benchmark
MIN_MAP_N = 15       # games with a summary on the map needed for the hit/miss and marks-hit tables
hit_ = lambda v, b, d: v is not None and b is not None and (v - b) * d >= 0


def mark_stats(get, d, rows, ref_rows, oget=None):
    b = med([get(x) for x in ref_rows if x[0]["win"]])
    h = [x for x in rows if get(x) is not None and hit_(get(x), b, d)]
    m = [x for x in rows if get(x) is not None and not hit_(get(x), b, d)]
    return {"v": b, "loss": med([get(x) for x in ref_rows if not x[0]["win"]]),
            "hit": [len(h), sum(x[0]["win"] for x in h)], "miss": [len(m), sum(x[0]["win"] for x in m)],
            "opp": med([med([oget(o) for o in x[2]]) for x in ref_rows]) if oget else None}


def bench_for(marks, rows, ref_rows):
    out, buckets = {}, defaultdict(lambda: [0, 0])
    for k, d, get, oget, _ in marks:
        out[k] = mark_stats(get, d, rows, ref_rows, oget)
    for x in rows:
        # a mark that wasn't reached (no Castle in the game) or has no data counts as missed
        n = sum(hit_(get(x), out[k]["v"], d) for k, d, get, _, _ in marks)
        lab = next(l for l, lo, hi in BUCKETS if lo <= n <= hi)
        buckets[lab][0] += 1
        buckets[lab][1] += x[0]["win"]
    return out, [[lab, *buckets[lab]] for lab, _, _ in BUCKETS]


squad_rows, seen = [], set()          # one row per squad game, from whichever squad player has the summary
for name in NAMES:
    for x in summ[name]:
        if x[0]["id"] not in seen:
            seen.add(x[0]["id"])
            squad_rows.append(x)
maps_out = {}
for m in sorted({r["map"] for r in games if r["map"]}):
    mg = [r for r in games if r["map"] == m]
    if len(mg) < 5:
        continue
    entry = {"n": len(mg), "w": sum(r["win"] for r in mg), "players": {}, "team": {}}
    sq_map = [x for x in squad_rows if x[0]["map"] == m]
    for t in WINDOWS:
        tm = {}
        for k, d, get, _, team in marks_for(t):
            if team:
                src = "map" if sum(1 for x in sq_map if x[0]["win"] and get(x) is not None) >= MIN_MAP_W else "all"
                rs = sq_map if src == "map" else squad_rows
                tm[k[:-len(str(t))]] = {**mark_stats(get, d, rs, rs), "src": src}
        entry["team"][str(t)] = tm
    for name in NAMES:
        pg = [r for r in per_player[name] if r["map"] == m]
        if not pg:
            continue
        a_all = summ[name]
        a_map = [x for x in a_all if x[0]["map"] == m]
        wins_map = sum(x[0]["win"] for x in a_map)
        bsrc = "map" if wins_map >= MIN_MAP_W and len(a_map) >= MIN_MAP_N else "all"
        win_ = {}
        for t in WINDOWS:
            rs = a_map if bsrc == "map" else a_all
            bench, marks = bench_for(marks_for(t), rs, rs)
            win_[str(t)] = {"bench": bench, "marks": marks}
        ops = defaultdict(lambda: [0, 0])
        ops_civ = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        for x in a_map:
            if x[1].get("bo"):
                lab = opening(x[1]["bo"])
                for o in (ops[lab], ops_civ[x[1].get("civ")][lab]):
                    o[0] += 1
                    o[1] += x[0]["win"]
        entry["players"][name] = {
            "n": len(pg), "w": sum(r["win"] for r in pg), "nS": len(a_map), "bsrc": bsrc, "win": win_,
            "civs": [[c, n, w] for c, n, w in agg(pg, lambda r: r["civ"])],
            "open": sorted([[k, n, w] for k, (n, w) in ops.items()], key=lambda r: -r[1]),
            "openCiv": {c: sorted([[k, n, w] for k, (n, w) in v.items()], key=lambda r: -r[1]) for c, v in ops_civ.items() if c}}
    maps_out[m] = entry
details["maps"] = maps_out
# openings by civ on all maps, the fallback when a civ has few games on the chosen map
oca = {}
for name in NAMES:
    m_ = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for x in summ[name]:
        if x[1].get("bo") and x[1].get("civ"):
            o = m_[x[1]["civ"]][opening(x[1]["bo"])]
            o[0] += 1
            o[1] += x[0]["win"]
    oca[name] = {c: sorted([[k, n, w] for k, (n, w) in v.items()], key=lambda r: -r[1]) for c, v in m_.items()}
details["openCivAll"] = oca
details["marks"] = {str(t): [k for k, *_ in marks_for(t)] for t in WINDOWS}

# ---------------------------------------------------------------- what drives wins (the "Moneyball" analysis)
# Game-level model: each stat is our team minus the enemy team (per-player averages) at T minutes,
# with the team MMR gap as a control so a stat only counts for what it adds beyond team strength.
# Only games still going 2+ minutes after T, so the stat is measured before the game is decided.
# Importance = rise in cross-validated log-loss when the stat is dropped; 95% CIs from a bootstrap.
DRIVERS = [("trade", "Villager trade", "villagers"), ("vil", "Villager lead", "villagers"), ("gather", "Gather-rate lead", "per min"),
           ("army", "Army lead", "military score"), ("feudal", "Feudal Age lead", "seconds")]


def game_feats(x, t):
    ours, theirs = team_split(x)
    if not ours or not theirs:
        return None
    avg = lambda ps, f: (lambda v: None if not v or None in v else sum(v) / len(v))([f(p) for p in ps])
    d = lambda f: (lambda a, b: None if a is None or b is None else a - b)(avg(ours, f), avg(theirs, f))
    lost = lambda ps: (lambda v: None if None in v else sum(v))([vlost_by(p, t) for p in ps])
    lo, lt = lost(ours), lost(theirs)
    fe = d(lambda p: p["m"][IDX["feudal"]])
    return {"trade": None if lo is None or lt is None else (lt - lo) / len(ours), "vil": d(lambda p: curve_at(p, "cv", t)),
            "gather": d(lambda p: curve_at(p, "cr", t)), "army": d(lambda p: army_at(p, t)), "feudal": None if fe is None else -fe}


def logit_fit(Xm, ym, lam=1.0):
    w = np.zeros(Xm.shape[1])
    pen = np.full(Xm.shape[1], lam)
    pen[0] = 0
    for _ in range(60):
        p = 1 / (1 + np.exp(-Xm @ w))
        g = Xm.T @ (ym - p) - pen * w
        H = (Xm * (p * (1 - p))[:, None]).T @ Xm + np.diag(pen)
        step = np.linalg.solve(H, g)
        w += step
        if np.max(np.abs(step)) < 1e-8:
            break
    return w


def cv_loss(Xm, ym, reps=5):
    tot, n = 0.0, len(ym)
    for rep in range(reps):
        idx = list(range(n))
        random.Random(100 + rep).shuffle(idx)
        for f in range(5):
            te = idx[f::5]
            tr = [i for i in idx if i not in set(te)]
            w = logit_fit(Xm[tr], ym[tr])
            p = np.clip(1 / (1 + np.exp(-Xm[te] @ w)), .01, .99)
            tot -= float(np.sum(ym[te] * np.log(p) + (1 - ym[te]) * np.log(1 - p)))
    return tot / (n * reps)


def auc(p, ym):
    pos, neg = p[ym == 1], p[ym == 0]
    if not len(pos) or not len(neg):
        return None
    return float(np.mean([(a > b) + .5 * (a == b) for a in pos for b in neg]))


drivers = {}
feat_rows = []
for t in (10, 15):
    rows = []
    for x in squad_rows:
        r = x[0]
        if (r["dur"] or 0) < t * 60 + 120 or not (r["tm"] and r["om"]):
            continue
        f = game_feats(x, t)
        if f and None not in f.values():
            rows.append((r, f))
            feat_rows.append({"t": t, "id": r["id"], "map": r["map"], "win": r["win"], "mmr_gap": r["tm"] - r["om"], **f})
    keys = [k for k, _, _ in DRIVERS]
    if len(rows) < 60:
        drivers[str(t)] = {"n": len(rows)}
        continue
    raw = np.array([[r["tm"] - r["om"]] + [f[k] for k in keys] for r, f in rows], dtype=float)
    mu, sd = raw.mean(0), raw.std(0)
    sd[sd == 0] = 1
    Z = (raw - mu) / sd
    yv = np.array([r["win"] for r, _ in rows], dtype=float)
    X1 = np.hstack([np.ones((len(yv), 1)), Z])
    full = cv_loss(X1, yv)
    base = cv_loss(X1[:, :2], yv)                       # intercept + MMR gap only
    w = logit_fit(X1, yv)
    rng = np.random.default_rng(7)
    boots = []
    for _ in range(300):
        bi = rng.integers(0, len(yv), len(yv))
        boots.append(logit_fit(X1[bi], yv[bi]))
    boots = np.array(boots)
    feats = []
    for j, (k, lab, unit) in enumerate(DRIVERS):
        col = j + 2
        keep = [c for c in range(X1.shape[1]) if c != col]
        lo, hi = np.percentile(boots[:, col], [2.5, 97.5])
        feats.append({"k": k, "label": lab, "unit": unit, "sd": round(float(sd[j + 1]), 1), "or": round(float(np.exp(w[col])), 2),
                      "orLo": round(float(np.exp(lo)), 2), "orHi": round(float(np.exp(hi)), 2),
                      "imp": round(cv_loss(X1[:, keep], yv) - full, 4),
                      "alone": round(auc(Z[:, j + 1], yv) or 0, 3)})
    p_full = 1 / (1 + np.exp(-X1 @ w))
    wm = logit_fit(X1[:, :2], yv)
    drivers[str(t)] = {"n": len(yv), "w": int(yv.sum()), "lossBase": round(base, 4), "lossFull": round(full, 4),
                       "aucMmr": round(auc(X1[:, :2] @ wm, yv) or 0, 3), "aucFull": round(auc(p_full, yv) or 0, 3),
                       "mmr": {"sd": round(float(sd[0]), 1), "or": round(float(np.exp(w[1])), 2),
                               "orLo": round(float(np.exp(np.percentile(boots[:, 1], 2.5))), 2), "orHi": round(float(np.exp(np.percentile(boots[:, 1], 97.5))), 2)},
                       "features": sorted(feats, key=lambda f: -f["imp"])}
# Pick the three: forward selection on cross-validated log-loss (MMR gap always in). Stats are taken at
# 10 minutes first, the window least affected by who is already winning, while each adds at least
# MIN_GAIN; the remaining slots are filled the same way at 15 minutes, given what's already picked.
MIN_GAIN = 0.005
fs = {}
for t in (10, 15):
    rs = [r for r in feat_rows if r["t"] == t]
    if len(rs) >= 60:
        keys = [k for k, _, _ in DRIVERS]
        raw = np.array([[r["mmr_gap"]] + [r[k] for k in keys] for r in rs], dtype=float)
        sd = raw.std(0)
        sd[sd == 0] = 1
        fs[t] = (np.hstack([np.ones((len(rs), 1)), (raw - raw.mean(0)) / sd]), np.array([r["win"] for r in rs], dtype=float), keys)


def sel_loss(t, sel):
    X_, y_, keys = fs[t]
    return cv_loss(X_[:, [0, 1] + [2 + keys.index(k) for k in sel]], y_, reps=10)


top, steps = [], []
for t in (10, 15):
    if t not in fs:
        continue
    cur = sel_loss(t, top)
    while len(top) < 3:
        cand = sorted((sel_loss(t, top + [k]), k) for k, _, _ in DRIVERS if k not in top)
        if not cand or (t == 10 and cur - cand[0][0] < MIN_GAIN):
            break
        steps.append([t, cand[0][1], round(cur - cand[0][0], 4)])
        top.append(cand[0][1])
        cur = cand[0][0]
drivers["top"] = top
drivers["steps"] = steps
details["drivers"] = drivers

# the three as team marks on each map: median in wins (map, or all maps when too few), and win rate by marks hit
LAB3 = {k: lab for k, lab, _ in DRIVERS}
for m, entry in maps_out.items():
    sq_map = [x for x in squad_rows if x[0]["map"] == m]
    t3 = {}
    for t in WINDOWS:
        get = {k: (lambda x, k=k, t=t: (game_feats(x, t) or {}).get(k)) for k in top}
        ok = lambda x: (x[0]["dur"] or 0) >= t * 60
        src = "map" if sum(1 for x in sq_map if x[0]["win"] and ok(x)) >= MIN_MAP_W else "all"
        rs = [x for x in (sq_map if src == "map" else squad_rows) if ok(x)]
        st_ = {k: mark_stats(get[k], 1, rs, rs) for k in top}
        b = defaultdict(lambda: [0, 0])
        for x in rs:
            n = sum(hit_(get[k](x), st_[k]["v"], 1) for k in top)
            lab = "3" if n == 3 else "2" if n == 2 else "0-1"
            b[lab][0] += 1
            b[lab][1] += x[0]["win"]
        t3[str(t)] = {"src": src, "n": len(rs), "stats": st_, "marks": [[l, *b[l]] for l in ("0-1", "2", "3")]}
    entry["three"] = t3
details["threeLabels"] = {k: LAB3[k] for k in top}
with open(os.path.join(ROOT, "data", "game_features.csv"), "w") as f_:
    cols = ["t", "id", "map", "win", "mmr_gap"] + [k for k, _, _ in DRIVERS]
    f_.write(",".join(cols) + "\n")
    for row in feat_rows:
        f_.write(",".join(str(round(row[c], 2)) if isinstance(row[c], float) else str(row[c]) for c in cols) + "\n")

# ---------------------------------------------------------------- last 10 games review
# For each of the last 10 squad games: the three team marks (target = median in wins on that map,
# or all maps when the map has too few), and per player each stat against their own median in wins.
REV_KEYS = [("feudal", -1, 0), ("v10", 1, 600), ("r10", 1, 600), ("castle", -1, 0), ("m15", 1, 900), ("vl15", -1, 900)]   # first-15-minute stats you control; K/D left out, it mostly restates the result
pstat = lambda me, k: vlost_by(me, 15) if k == "vl15" else me["m"][IDX[k]]
rev_ref = {}
for name in NAMES:
    a = summ[name]
    for k, d, _ in REV_KEYS:
        vals = [pstat(x[1], k) for x in a if pstat(x[1], k) is not None]
        if len(vals) >= 20:
            q = statistics.quantiles(vals, n=4)
            rev_ref[(name, k)] = (med([pstat(x[1], k) for x in a if x[0]["win"] and pstat(x[1], k) is not None]), (q[2] - q[0]) or 1)
glob3 = {}
for t in (10, 15):
    for k in top:
        glob3[(t, k)] = med([(game_feats(x, t) or {}).get(k) for x in squad_rows if x[0]["win"] and (x[0]["dur"] or 0) >= t * 60])
recent = []
for r in sorted(games, key=lambda r: r["t"])[-10:][::-1]:
    c = cache.get(str(r["id"]))
    g = {"id": r["id"], "date": r["local"].strftime("%Y-%m-%d"), "t": r["local"].strftime("%H:%M"), "map": r["map"], "size": r["size"],
         "win": r["win"], "dur": r["dur"], "gap": (r["tm"] - r["om"]) if r["tm"] and r["om"] else None, "civ": r["mem"], "oc": r["oc"],
         "sum": bool(c and not c.get("missing") and c.get("p")), "three": {}, "players": {}}
    if g["sum"]:
        mine = [(n, c["p"].get(str(ID_BY[n]))) for n in NAMES if n in r["mem"]]
        mine = [(n, me) for n, me in mine if me]
        if mine:
            opp = [v for v in c["p"].values() if v.get("team") is not None and v.get("team") != mine[0][1].get("team")]
            x = (r, mine[0][1], opp)
            for t in (10, 15):
                if (r["dur"] or 0) < t * 60:
                    continue
                f = game_feats(x, t) or {}
                ms = maps_out.get(r["map"], {}).get("three", {}).get(str(t), {})
                row = {}
                for k in top:
                    tgt = ms.get("stats", {}).get(k, {}).get("v") if ms.get("src") == "map" else None
                    tgt = tgt if tgt is not None else glob3.get((t, k))
                    v = f.get(k)
                    row[k] = [None if v is None else round(v, 1), None if tgt is None else round(tgt, 1), None if v is None or tgt is None else v >= tgt]
                g["three"][str(t)] = row
        for n, me in mine:
            st_ = []
            for k, d, need in REV_KEYS:
                v = pstat(me, k)
                ref = rev_ref.get((n, k))
                if v is None or not ref or ref[0] is None or (r["dur"] or 0) < need:
                    continue
                st_.append([k, v, ref[0], round(d * (v - ref[0]) / ref[1], 2)])
            g["players"][n] = {"civ": me.get("civ"), "open": opening(me["bo"]) if me.get("bo") else None, "stats": st_}
    recent.append(g)
details["recent"] = recent

# ---------------------------------------------------------------- last 10 games: what's trending
# For the Summary tab's trend charts: each player's value of the head-to-head stats in each of the
# last 10 games (oldest first), their usual (median of their earlier games with a summary), and
# per-resource gather curves over their last-10 games against their earlier games.
last_ids = [g["id"] for g in recent][::-1]
last_set = set(last_ids)
trend = {"games": [{"id": g["id"], "date": g["date"], "t": g["t"], "map": g["map"], "size": g["size"], "win": g["win"], "sum": g["sum"]} for g in recent[::-1]],
         "m": {}, "usual": {}, "nUsual": {}, "res": {}, "resUsual": {}, "nRes": {}, "nResUsual": {}}


def res_curves(ps):
    out = {r: [med([p["rr"][r][m] for p in ps]) for m in range(CURVE_MIN + 1)] for r in RES_KEYS}
    out["total"] = [med([tot_([p["rr"][r][m] for r in RES_KEYS]) for p in ps]) for m in range(CURVE_MIN + 1)]
    return out


for name in NAMES:
    pid = str(ID_BY[name])
    vals = {k: [] for k in OT_KEYS}
    for gid in last_ids:
        c = cache.get(str(gid))
        me = (c.get("p") or {}).get(pid) if c and not c.get("missing") else None
        for k in OT_KEYS:
            vals[k].append(me["m"][IDX[k]] if me else None)
    if not any(v is not None for k in OT_KEYS for v in vals[k]):
        continue
    earlier = [x[1] for x in summ[name] if x[0]["id"] not in last_set]
    trend["m"][name] = vals
    trend["usual"][name] = {k: med([m["m"][IDX[k]] for m in earlier]) for k in OT_KEYS}
    trend["nUsual"][name] = len(earlier)
    now_r = [x[1] for x in summ[name] if x[0]["id"] in last_set and "rr" in x[1]]
    then_r = [m for m in earlier if "rr" in m]
    trend["nRes"][name], trend["nResUsual"][name] = len(now_r), len(then_r)
    if now_r:
        trend["res"][name] = res_curves(now_r)
    if then_r:
        trend["resUsual"][name] = res_curves(then_r)
details["recentTrend"] = trend

# ---------------------------------------------------------------- since your last session
last = list(by_sess.values())[-1] if by_sess else []
if last:
    ids = {r["id"] for r in last}
    who = [n for n in NAMES if any(n in r["mem"] for r in last)]
    mm = {(n, x["id"]): x["mmr"] for n in NAMES for x in per_player[n]}
    rating = {}
    for n in who:
        for size in sorted({r["size"] for r in last if n in r["mem"]}):
            first = next((mm.get((n, r["id"])) for r in last if n in r["mem"] and r["size"] == size and mm.get((n, r["id"]))), None)
            cur = (profiles[n]["ratings"].get(f"{size}v{size}") or [None])[0]
            if first and cur:
                rating.setdefault(n, []).append([f"{size}v{size}", first, cur])
    form = {}
    for n in who:
        a = sorted(per_player[n], key=lambda r: r["t"])
        before = [r for r in a if r["id"] not in ids and r["t"] < last[0]["t"]][-20:]
        form[n] = [wl(before), wl(a[-20:])]
    changed, fixes = [], []
    for n in who:
        a = summ[n]
        sess_ = [x for x in a if x[0]["id"] in ids]
        prior = [x for x in a if x[0]["t"] < last[0]["t"]][-RECENT:]
        if not sess_:
            continue
        lost = [x for x in sess_ if not x[0]["win"]]
        for k in list(FOCUS_KEYS) + ["vlost"]:
            st_ = KST[n].get(k)
            d = FOCUS_KEYS.get(k, (-1, 1))[0]
            sv, pv = med([mval(x, k) for x in sess_]), med([mval(x, k) for x in prior])
            if st_ and sv is not None and pv is not None and len(prior) >= 10:
                z = round(d * (sv - pv) / st_["iqr"], 2)
                if abs(z) >= .3:
                    changed.append({"p": n, "k": k, "sess": sv, "usual": pv, "z": z, "n": sum(1 for x in sess_ if mval(x, k) is not None)})
        for t in focus.get(n, []):
            if t.get("hit"):
                continue
            src = lost or sess_
            v = med([mval(x, t["k"]) for x in src])
            t["last"] = med([mval(x, t["k"]) for x in sess_])
            st_ = KST[n].get(t["k"])
            if v is not None and st_:
                gap = t["dir"] * (t["target"] - v) / st_["iqr"]
                if gap > 0:
                    fixes.append({"type": "target", "p": n, "k": t["k"], "val": v, "ref": t["target"], "score": round(gap, 2), "inLosses": bool(lost), "n": len(src)})
    for c_ in changed:
        if c_["z"] < 0:
            fixes.append({"type": "usual", "p": c_["p"], "k": c_["k"], "val": c_["sess"], "ref": c_["usual"], "score": round(-c_["z"], 2), "n": c_["n"]})
    hits = []
    for lk in leaks:
        if lk[5] <= 0 or lk[6] > -1:
            continue
        if lk[0] == "Map":
            xs = [r for r in last if r["map"] == lk[1]]
        elif lk[0] == "Enemy civ":
            xs = [r for r in last if lk[1] in r["oc"]]
        elif lk[0] == "Civ":
            pn, cv = lk[1].split("|")
            xs = [r for r in last if r["mem"].get(pn) == cv]
        else:
            continue
        if xs:
            hits.append([lk[0], lk[1], len(xs), sum(r["win"] for r in xs), lk[2], lk[3]])
    if not fixes and hits:
        h = max(hits, key=lambda x: x[2] - x[3])
        fixes.append({"type": "leak", "leak": h})
    changed.sort(key=lambda c_: -abs(c_["z"]))
    fixes.sort(key=lambda f: -f.get("score", 0))
    d0 = last[0]["local"]
    analysis["last"] = {
        "date": d0.strftime("%Y-%m-%d"), "start": d0.strftime("%H:%M"), "daysAgo": (now.astimezone(TZ).date() - d0.date()).days,
        "who": who, "n": len(last), "w": sum(r["win"] for r in last),
        "games": [{"t": r["local"].strftime("%H:%M"), "map": r["map"], "size": r["size"], "win": r["win"], "dur": r["dur"],
                   "gap": (r["tm"] - r["om"]) if r["tm"] and r["om"] else None, "civ": r["mem"], "oc": r["oc"],
                   "sum": str(r["id"]) in cache and not cache[str(r["id"])].get("missing")} for r in last],
        "rating": rating, "form": form, "changed": changed[:4], "fix": fixes[0] if fixes else None, "leakHits": hits}

# ---------------------------------------------------------------- write
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
with open(cache_fn, "w") as f:
    json.dump(cache, f, separators=(",", ":"))
with open(targets_fn, "w") as f:
    json.dump(targets, f, indent=1)
for fn, obj in (("summary.json", summary), ("analysis.json", analysis), ("details.json", details)):
    with open(os.path.join(ROOT, "data", fn), "w") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
print(f"{len(games)} unique ranked team games; {len(by_sess)} sessions; model on {model['n']} games")
