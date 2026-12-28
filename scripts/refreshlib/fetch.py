"""Pull squad profiles and ranked team games from AoE4World and normalise them."""
import time
from collections import defaultdict
from datetime import datetime

from refreshlib.statsutil import avg_mmr


def _who(x):
    return {"id": x.get("profile_id"), "name": x.get("name"), "civ": x.get("civilization"), "mmr": x.get("mmr"), "rating": x.get("rating")}


def fetch_games(get, players, by_id, tz, fixture):
    """Return (profiles, games, per_player). Games are unique and sorted by start time."""
    PLAYERS = players
    BY_ID = by_id
    TZ = tz
    FIXTURE = fixture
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
               "oc": [x["civilization"] for x in opp],
               # every player's id, name and rating, for the cheater check (opponents) and its rating peers (everyone)
               "opp": [_who(x) for x in opp], "side": [_who(x) for x in mine],
               "rd": {BY_ID[x["profile_id"]]: x.get("rating_diff") for x in mine if x["profile_id"] in BY_ID}}
        games.append(row)
        for x in mine:
            if x["profile_id"] in BY_ID:
                per_player[BY_ID[x["profile_id"]]].append({**row, "civ": x["civilization"], "mmr": x.get("mmr"),
                                                          "mates": [n for n in mem if n != BY_ID[x["profile_id"]]]})
    games.sort(key=lambda r: r["t"])

    return profiles, games, per_player
