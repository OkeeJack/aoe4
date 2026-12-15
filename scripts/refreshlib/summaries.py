"""Fetch each game summary once and reduce it into data/game_metrics.json.

Missing summaries (AoE4World 404/410) are remembered. A summary that was not up
yet is retried on every run for 3 days; older misses are left for a later run.
"""
import json, os, re, time, urllib.error
from datetime import timedelta

M_KEYS = ["feudal", "castle", "imperial", "v5", "v10", "v15", "v20", "r10", "r15", "g10", "g15", "m10", "m15", "apm", "kd", "vlost", "kills"]
CURVE_MIN = 25
RES_KEYS = ("food", "wood", "gold")
CACHE_V = 11         # bump when reduce_player stores new fields; old entries are re-fetched (v4: build orders, v5: landmark ages, v6: army curve, v7: squad upgrades and buildings, v8: squad per-resource gather curves, v9: units made by 20 min, v10: buildings by 15 min and second build time, v11: second build time across all entries of a building)
DEATH_MIN = 40       # villager deaths are bucketed by minute, last bucket = 40+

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


def refresh_summaries(get, games, now, fixture, cache_path, squad_ids):
    """Fill the summary cache. Returns the cache dict (also written to cache_path)."""
    FIXTURE = fixture
    cache_fn = cache_path
    SQUAD_IDS = squad_ids
    if os.path.exists(cache_fn):
        with open(cache_fn) as f:
            cache = json.load(f)
    else:
        cache = {}
    for _c in cache.values():          # older cache entries have fewer stats; pad until they are re-fetched
        for _p in (_c.get("p") or {}).values():
            _p["m"] = (_p.get("m") or []) + [None] * (len(M_KEYS) - len(_p.get("m") or []))
    fetched = 0
    MAX_FETCH = int(os.environ.get("MAX_SUMMARY_FETCH", "900"))
    BUDGET = float(os.environ.get("SUMMARY_BUDGET_SEC", "1500"))   # stop fetching after ~25 min; the next run continues
    t_start = time.time()
    os.makedirs(os.path.dirname(cache_fn) or '.', exist_ok=True)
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

    return cache
