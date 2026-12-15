"""Fetch each game summary once and reduce it into data/game_metrics.json.

A summary that is not on AoE4World yet is retried every run for 3 days. Older
misses are retried a few at a time, with a backoff, and each miss is recorded
as not available, rate limited, timed out, or a parse error.
"""
import json, os, re, sys, time, traceback, urllib.error
from collections import Counter
from datetime import datetime, timedelta, timezone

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


# A summary AoE4World has not posted yet is retried every run for this long.
RECENT_RETRY_DAYS = 3
# Older misses are retried this many per run, then left until `next`.
OLD_RETRY_CAP = 15
REASON_KEYS = ("not_available", "rate_limited", "timeout", "parse_error", "http_error", "not_fetched")


def quarter_label(d):
    """Same quarter labels as the head-to-head chart (UTC start time)."""
    return f"{d.year} Q{(d.month - 1) // 3 + 1}"


def classify_summary_error(exc, fixture=False):
    """Why a summary fetch failed, or None when the error is a bug to re-raise.

    JSON that does not parse is a parse error. FileNotFoundError is 'not
    available' only in fixture mode, where a missing file stands in for a 404.
    """
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (404, 410):
            return "not_available"
        if exc.code == 429:
            return "rate_limited"
        return "http_error"
    if isinstance(exc, json.JSONDecodeError):
        return "parse_error"
    if isinstance(exc, FileNotFoundError) and fixture:
        return "not_available"
    if isinstance(exc, urllib.error.URLError) or isinstance(exc, (TimeoutError, ConnectionError)):
        return "timeout"
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (110, 111):  # ETIMEDOUT, ECONNREFUSED
        return "timeout"
    return None


def backoff_days(tries, reason):
    """Days to wait after an older miss. 404s back off further than blips."""
    step = 2 ** max(0, tries - 1)
    if reason == "not_available":
        return min(30, 7 * step)
    if reason == "parse_error":
        return min(14, step)
    return min(7, step)


def backoff_due(entry, now):
    nxt = (entry or {}).get("next")
    if not nxt:
        return True
    due = datetime.fromisoformat(nxt.replace("Z", "+00:00"))
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    return now >= due


def _remember_failure(cache, gid, prev, reason, now, game_time):
    """Record a miss. Games newer than 3 days stay due every run; older ones wait out the backoff."""
    entry = {"missing": True, "v": CACHE_V, "reason": reason}
    if now - game_time > timedelta(days=RECENT_RETRY_DAYS):
        tries = ((prev or {}).get("tries") or 0) + 1
        entry["tries"] = tries
        entry["next"] = (now + timedelta(days=backoff_days(tries, reason))).strftime("%Y-%m-%dT%H:%M:%SZ")
    cache[gid] = entry


def _log_failure(game_id, reason, exc):
    if reason == "parse_error":
        print(f"PARSE ERROR game {game_id}: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        return
    if reason == "not_available":
        print(f"summary {game_id}: not available ({getattr(exc, 'code', 'missing')})")
    elif reason == "rate_limited":
        print(f"summary {game_id}: rate limited (429)")
    elif reason == "timeout":
        print(f"summary {game_id}: timeout ({exc})")
    else:
        print(f"summary {game_id}: {reason} ({type(exc).__name__}: {exc})", file=sys.stderr)


def coverage_report(games, cache):
    """Games with a summary over games played, overall and by quarter, plus why the rest are missing."""
    periods, reasons = {}, Counter()
    with_summary = 0
    for r in games:
        c = cache.get(str(r["id"]))
        bucket = periods.setdefault(quarter_label(r["t"]), {"period": quarter_label(r["t"]), "withSummary": 0, "total": 0})
        bucket["total"] += 1
        if c and not c.get("missing"):
            with_summary += 1
            bucket["withSummary"] += 1
        elif c and c.get("missing"):
            reasons[c.get("reason") or "not_available"] += 1
        else:
            reasons["not_fetched"] += 1
    return {
        "withSummary": with_summary,
        "total": len(games),
        "periods": sorted(periods.values(), key=lambda p: (int(p["period"][:4]), int(p["period"][-1]))),
        "reasons": {k: reasons[k] for k in REASON_KEYS},
    }


def refresh_summaries(get, games, now, fixture, cache_path, squad_ids):
    """Fill the summary cache. Returns (cache, report). The cache is also written to cache_path."""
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
    old_retries = 0
    counts = Counter()
    MAX_FETCH = int(os.environ.get("MAX_SUMMARY_FETCH", "900"))
    BUDGET = float(os.environ.get("SUMMARY_BUDGET_SEC", "1500"))   # stop fetching after ~25 min; the next run continues
    t_start = time.time()
    os.makedirs(os.path.dirname(cache_fn) or ".", exist_ok=True)
    for r in reversed(games):          # newest first, so recent games are always covered
        gid = str(r["id"])
        c = cache.get(gid)
        if c and not c.get("missing") and c.get("v") == CACHE_V:
            continue
        if fetched >= MAX_FETCH:
            continue
        # Already known to be missing, and old enough that AoE4World has had its 3 days.
        old_missing = bool(c and c.get("missing") and now - r["t"] > timedelta(days=RECENT_RETRY_DAYS))
        if old_missing and (old_retries >= OLD_RETRY_CAP or not backoff_due(c, now)):
            continue
        if time.time() - t_start > BUDGET:
            print("summary time budget reached; continuing next run")
            break
        if old_missing:
            old_retries += 1
        try:
            s = get(f"/players/{r['pid']}/games/{r['id']}/summary?camelize=true", base="https://aoe4world.com", tries=2, timeout=20)
        except Exception as exc:
            reason = classify_summary_error(exc, bool(fixture))
            if reason is None:
                print(f"summary {gid}: unexpected error", file=sys.stderr)
                traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
                raise
            # A summary we already stored that has since 404'd: keep the numbers, stop retrying.
            if reason == "not_available" and c and c.get("p"):
                c["v"] = CACHE_V
            else:
                _remember_failure(cache, gid, c, reason, now, r["t"])
            counts[reason] += 1
            if reason != "not_available" or old_missing:
                _log_failure(gid, reason, exc)
            if not FIXTURE:
                time.sleep(0.5)
            continue
        try:
            dur = s.get("duration") or r["dur"]
            players = {str(p["profileId"]): reduce_player(p, dur, str(p["profileId"]) in SQUAD_IDS) for p in s.get("players", [])}
        except Exception as exc:
            counts["parse_error"] += 1
            _log_failure(gid, "parse_error", exc)
            raise
        fetched += 1
        cache[gid] = {"v": CACHE_V, "wr": s.get("winReason"), "p": players}
        if fetched % 50 == 0:
            print(f"  {fetched} summaries fetched ({time.time() - t_start:.0f}s)", flush=True)
            with open(cache_fn, "w") as f:
                json.dump(cache, f, separators=(",", ":"))
        if not FIXTURE:
            time.sleep(0.5)
    parts = [f"fetched {fetched} new"]
    labels = {"not_available": "not available", "rate_limited": "rate limited", "timeout": "timeout",
              "parse_error": "parse error", "http_error": "http error"}
    parts += [f"{counts[k]} {labels[k]}" for k in labels if counts[k]]
    if old_retries:
        parts.append(f"{old_retries} older retried")
    parts.append(f"{len(cache)} in cache")
    print("summaries: " + ", ".join(parts))
    if counts["parse_error"]:
        print(f"summary parse errors: {counts['parse_error']} (tracebacks above)", file=sys.stderr)
    with open(cache_fn, "w") as f:
        json.dump(cache, f, separators=(",", ":"))
    return cache, {"fetched": fetched, "byReason": {k: counts[k] for k in labels}, "oldRetries": old_retries}
