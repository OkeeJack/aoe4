"""Flag opponents whose game stats sit far outside what players at their rating do.

There is no public ban list for AoE4, so this is a statistical screen, not proof:
a smurf (a strong player on a new or low account) trips it the same way a cheat does.

For each opponent in a game with an AoE4World summary, every stat below is compared
with "peers": every player in our summarized games (both teams, all games) whose
MMR is within PEER_BAND of theirs, widened until there are MIN_PEERS of them. Civs
differ a lot (an Abbasid or Chinese boom has far more villagers at 10 minutes than
an English one), so each value is first shifted by its civ's usual offset.

Distance is a robust z-score: (value - peer median) / (1.4826 * peer MAD), signed so
that positive is always "better than they should be" (earlier ages, more villagers,
higher gather rate, more APM, better K/D). Stats that measure the same thing are
grouped and a group scores its highest stat.

A player is flagged when
  * two or more groups score Z_TWO or more, at least one of them economy, villagers or
    ages (APM and K/D alone are spam-clicking and stomps, not cheating), or
  * one economy, villager or age group scores Z_ONE or more.
"""
import math
import statistics as st
from collections import defaultdict

from refreshlib.summaries import M_KEYS

IDX = {k: i for i, k in enumerate(M_KEYS)}
GROUPS = {"ages": [("feudal", -1), ("castle", -1)], "vils": [("v10", 1), ("v15", 1)],
          "eco": [("r10", 1), ("r15", 1)], "apm": [("apm", 1)], "kd": [("kd", 1)]}
CORE = {"ages", "vils", "eco"}
STATS = [k for g in GROUPS.values() for k, _ in g]
DIR = {k: d for g in GROUPS.values() for k, d in g}
Z_TWO, Z_ONE = 3.5, 6.0
PEER_BAND, PEER_STEP, MIN_PEERS = 75, 25, 200
MIN_CIV = 25       # civs with fewer player-games than this get no civ offset
SHOW_Z = 2.5       # evidence lists stats at least this far out


def _tf(k, v):
    """K/D is a ratio, so compare it on a log scale."""
    return math.log(max(v, 0.05)) if k == "kd" else float(v)


def _untf(k, v):
    return math.exp(v) if k == "kd" else v


def _robust(vals):
    md = st.median(vals)
    mad = st.median([abs(x - md) for x in vals]) * 1.4826
    return md, mad


def _q(vals, p):
    v = sorted(vals)
    return v[min(len(v) - 1, int(p * len(v)))]


def _expected(gap):
    """Elo expectation from the team MMR gap (ours minus theirs)."""
    return 1 / (1 + 10 ** (-gap / 400))


def _quarter(t):
    return f"{t.year} Q{(t.month - 1) // 3 + 1}"


def build_cheaters(games, cache, by_id):
    squad = {str(i) for i in by_id}
    pool = []      # (mmr, civ, {stat: transformed value}) for every player-game with a summary
    targets = []   # (game row, opponent info, its pool entry)
    for r in games:
        g = cache.get(str(r["id"]))
        if not g or g.get("missing") or not g.get("p"):
            continue
        people = {str(x["id"]): x for x in (r.get("opp") or []) + (r.get("side") or []) if x.get("id") is not None}
        ours = _squad_team(g, squad)
        for pid, x in g["p"].items():
            m = x.get("m")
            if not m:
                continue
            who = people.get(pid, {})
            mmr = who.get("mmr") or who.get("rating")
            enemy = x.get("team") != ours
            if mmr is None:   # no rating for this player: use that side's average
                mmr = r.get("om") if enemy else r.get("tm")
            vals = {k: _tf(k, m[IDX[k]]) for k in STATS if m[IDX[k]] is not None}
            entry = (mmr, x.get("civ") or who.get("civ"), vals)
            pool.append(entry)
            if enemy and pid not in squad:
                targets.append((r, {"id": int(pid) if pid.isdigit() else pid, "name": who.get("name"), "civ": entry[1], "mmr": mmr}, entry))

    if not pool:
        return None

    # civ offsets: how far each civ's median sits from everyone's, per stat
    glob = {k: st.median([e[2][k] for e in pool if k in e[2]]) for k in STATS}
    by_civ = defaultdict(list)
    for e in pool:
        by_civ[e[1]].append(e)
    off = {}
    for c, es in by_civ.items():
        for k in STATS:
            v = [e[2][k] for e in es if k in e[2]]
            off[c, k] = st.median(v) - glob[k] if len(v) >= MIN_CIV else 0.0
    adj = [(e[0], {k: v - off[e[1], k] for k, v in e[2].items()}) for e in pool]
    rated = sorted((a for a in adj if a[0] is not None), key=lambda a: a[0])

    def peers(mmr):
        if mmr is None or len(rated) < MIN_PEERS:
            return adj, None
        band = PEER_BAND
        while True:
            ps = [a for a in rated if abs(a[0] - mmr) <= band]
            if len(ps) >= MIN_PEERS or band > 1000:
                return ps, band
            band += PEER_STEP

    peer_cache = {}
    flagged_games = {}
    opp_checked = 0
    for r, who, (mmr, civ, vals) in targets:
        opp_checked += 1
        key = None if mmr is None else round(mmr / 5) * 5
        if key not in peer_cache:
            ps, band = peers(key)
            ref = {}
            for k in STATS:
                v = [p[1][k] for p in ps if k in p[1]]
                if len(v) >= 30:
                    md, mad = _robust(v)
                    lo, hi = _q(v, 0.01), _q(v, 0.99)
                    ref[k] = (md, mad, hi if DIR[k] > 0 else lo)
            peer_cache[key] = (ref, band, len(ps))
        ref, band, npeer = peer_cache[key]
        zs, evid = {}, []
        for k in STATS:
            if k not in vals or k not in ref or ref[k][1] <= 0:
                continue
            md, mad, top = ref[k]
            a = vals[k] - off[civ, k]
            z = DIR[k] * (a - md) / mad
            zs[k] = z
            if z >= SHOW_Z:
                evid.append({"k": k, "v": round(_untf(k, vals[k]), 2), "typ": round(_untf(k, md + off[civ, k]), 2),
                             "top": round(_untf(k, top + off[civ, k]), 2), "z": round(z, 1)})
        gz = {g: max((zs[k] for k, _ in ks if k in zs), default=None) for g, ks in GROUPS.items()}
        gz = {g: z for g, z in gz.items() if z is not None}
        hi = {g for g, z in gz.items() if z >= Z_TWO}
        flag = (len(hi) >= 2 and hi & CORE) or any(gz.get(g, 0) >= Z_ONE for g in CORE)
        if not flag:
            continue
        evid.sort(key=lambda e: -e["z"])
        sus = {**who, "mmr": None if mmr is None else round(mmr), "peers": npeer, "band": band,
               "groups": {g: round(z, 1) for g, z in gz.items()}, "stats": evid}
        flagged_games.setdefault(r["id"], (r, []))[1].append(sus)

    # every checked game, for the record and trend
    checked = []
    for r in games:
        g = cache.get(str(r["id"]))
        if g and not g.get("missing") and g.get("p"):
            checked.append(r)

    def rec(rows):
        n = len(rows)
        w = sum(x["win"] for x in rows)
        gapped = [x for x in rows if x.get("tm") is not None and x.get("om") is not None]
        exp = sum(_expected(x["tm"] - x["om"]) for x in gapped)
        rd = [v for x in rows for v in (x.get("rd") or {}).values() if v is not None]
        return {"n": n, "w": w, "nGap": len(gapped), "wGap": sum(x["win"] for x in gapped), "exp": round(exp, 1),
                "rd": sum(rd) if rd else None, "nRd": len(rd)}

    fl_rows = [flagged_games[i][0] for i in flagged_games]
    clean = [r for r in checked if r["id"] not in flagged_games]
    tq = defaultdict(lambda: [0, 0])
    for r in checked:
        q = _quarter(r["local"])
        tq[q][0] += 1
        tq[q][1] += r["id"] in flagged_games

    out_games = []
    for r, sus in sorted(flagged_games.values(), key=lambda t: t[0]["t"], reverse=True):
        gap = None if r.get("tm") is None or r.get("om") is None else round(r["tm"] - r["om"])
        out_games.append({"id": r["id"], "date": r["local"].strftime("%Y-%m-%d"), "map": r.get("map"), "size": r.get("size"),
                          "win": r["win"], "dur": r.get("dur"), "gap": gap, "exp": None if gap is None else round(_expected(gap) * 100),
                          "mem": r.get("mem"), "pid": r.get("pid"), "sus": sus})
    return {"rule": {"zTwo": Z_TWO, "zOne": Z_ONE, "band": PEER_BAND, "minPeers": MIN_PEERS, "show": SHOW_Z},
            "checked": len(checked), "total": len(games), "oppChecked": opp_checked, "pool": len(pool),
            "flagged": rec(fl_rows), "clean": rec(clean),
            "trend": [[q, n, f] for q, (n, f) in sorted(tq.items())],
            "games": out_games}


def _squad_team(g, squad):
    for pid, x in g["p"].items():
        if pid in squad:
            return x.get("team")
    return None
