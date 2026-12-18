"""Find fights that turned a game: big army-value trades that flipped which team had the bigger army.

Usage: tide_turners.py [year] [top]   reads full recordings (~/aoe4-replay-viewer/recordings/<year>*.rlog)
For every fight (kills of soldiers within GAP seconds of each other) it reports the value each side lost,
each team's standing army value just before and 60 s after, and the game's result. Ranked by how far the
army balance swung toward the squad, scaled by the value traded. Villager raids don't count as trades:
only soldiers count toward the value killed, so a pure raid scores near zero.
"""
import collections as C
import json, sys
from bisect import bisect_right
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unit_story as us  # noqa: E402

GAP, MIN_VALUE = 20, 1500
WRAPPED = Path.home() / "aoe4-wrapped/data"


def army_curve(g, team_of):
    """(times, {team: standing army value}) from spawns and deaths of soldiers."""
    ev = []
    for e in g.army:
        u = g.units[e]
        o = g.own(e, u["born"])
        if o not in team_of:
            continue
        v = g.value(e, o)
        if not v:
            continue
        ev.append((u["born"], team_of[o], v))
        if e in g.gone:
            ev.append((g.gone[e], team_of[o], -v))
    ev.sort()
    ts, cur, rows = [], C.Counter(), []
    for t, k, v in ev:
        cur[k] += v
        ts.append(t)
        rows.append(dict(cur))
    return ts, rows


def standing(ts, rows, t):
    i = bisect_right(ts, t)
    return rows[i - 1] if i else {}


def fights(g, team_of):
    ks = []
    for t, e, vo, ko, _ in sorted(g.kills):
        if e in g.units and vo in team_of and ko in team_of and team_of[vo] != team_of[ko] and us.kind(g.units[e]["bp"], g.units[e]["b"]) == "army":
            ks.append((t, team_of[vo], g.value(e, vo)))
    out, cur = [], []
    for k in ks:
        if cur and k[0] - cur[-1][0] > GAP:
            out.append(cur)
            cur = []
        cur.append(k)
    return out + ([cur] if cur else [])


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    top = int(sys.argv[2]) if len(sys.argv) > 2 else 25
    SQUAD_NAMES = {p["name"] for p in json.loads((WRAPPED / f"{year}_wrapped.json").read_text())["people"]}
    games = {}
    for f in WRAPPED.glob(f"{year}_*.json"):
        try:
            for g in json.loads(f.read_text()):
                if isinstance(g, dict) and "teams" in g:
                    games[str(g["game_id"])] = g
        except (ValueError, TypeError):
            pass
    found = []
    for f in sorted(us.RECS.glob(f"{year}*.rlog")):
        gid = f.stem.split("_")[-1]
        if gid not in games:
            continue
        g, meta = us.Game(f), games[gid]
        names = {o: p["name"] for o, p in g.P.items()}
        team_of = {o: p["team"] for o, p in g.P.items()}
        ours = {team_of[o] for o, n in names.items() if n in SQUAD_NAMES}
        if len(ours) != 1:
            continue
        us_t = ours.pop()
        won = any(x["player"]["result"] == "win" for t in meta["teams"] for x in t if x["player"]["name"] in SQUAD_NAMES)
        ts, rows = army_curve(g, team_of)
        for fl in fights(g, team_of):
            a, b = fl[0][0], fl[-1][0]
            lost = C.Counter()
            for _, k, v in fl:
                lost[k] += v
            mine, theirs = lost[us_t], sum(v for k, v in lost.items() if k != us_t)
            if mine + theirs < MIN_VALUE:
                continue
            pre, post = standing(ts, rows, a - 5), standing(ts, rows, b + 60)
            them = lambda r: sum(v for k, v in r.items() if k != us_t)  # noqa: E731
            share = lambda r: r.get(us_t, 0) / max(1, r.get(us_t, 0) + them(r))  # noqa: E731
            swing = share(post) - share(pre)
            flipped = share(pre) < 0.5 <= share(post)
            score = (theirs - mine) * (1 + 2 * max(0, swing)) * (1.5 if flipped else 1) * (1.2 if won else 1)
            found.append(dict(score=round(score), game=gid, map=meta["map"], date=meta["started_at"][:10], won=won,
                              at=us.clock(a), to=us.clock(b), killed=round(theirs), lost=round(mine),
                              before=[round(pre.get(us_t, 0)), round(them(pre))], after=[round(post.get(us_t, 0)), round(them(post))],
                              flipped=flipped, end=us.clock(g.end), rec=f.stem))
    found.sort(key=lambda r: -r["score"])
    for r in found[:top]:
        print(json.dumps(r, ensure_ascii=False))
    (Path.home() / f"aoe4-film/stories/{year}/tide_turners.json").write_text(json.dumps(found, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
