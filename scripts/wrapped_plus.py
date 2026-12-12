"""Extra offline data for the interactive edition (wrapped_page.py 2026 --plus)."""
import json
from datetime import datetime
from wrapped_stats import CFG, D, M, ROOT, TZ, person


def enrich(d, year):
    def load(suffix, fallback=None):
        p = D / f"{year}_{suffix}.json"
        return json.loads(p.read_text()) if p.exists() else fallback

    unique = {g["game_id"]: g for p in CFG["players"] for g in load(p["name"])}
    games = sorted(unique.values(), key=lambda g: g["started_at"])
    chat, reps = load("chat", {}), load("replays", {})
    metrics = json.loads((ROOT / "data/game_metrics.json").read_text())
    players = {p["id"]: p["name"] for p in d["people"]}
    matches = []
    for g in games:
        t = datetime.fromisoformat(g["started_at"].replace("Z", "+00:00")).astimezone(TZ)
        for team in g["teams"]:
            side = [x["player"] for x in team if x["player"]["profile_id"] in players]
            if not side or side[0]["result"] not in ("win", "loss"):
                continue
            matches.append(
                dict(
                    date=t.date().isoformat(),
                    mode=g["kind"][3:],
                    map=g["map"],
                    names=sorted([players[p["profile_id"]] for p in side], key=str.lower),
                    win=side[0]["result"] == "win",
                    dur=g["duration"] or 0,
                    id=g["game_id"],
                )
            )
    if [len(matches), sum(r["win"] for r in matches)] != d["squad"]["games"]:
        raise ValueError("Match files changed. Run wrapped_stats.py before building the page.")
    d["matches"] = matches
    d["through"] = matches[-1]["date"]
    # Link an existing local film review only if its game and a rematch with
    # the same opposing profile IDs appear in this year's downloaded matches.
    review = D.parents[1] / "aoe4-film/review"
    if (review / "index.html").exists() and (review / "session.json").exists():
        session = json.loads((review / "session.json").read_text())
        game_id = str(session.get("game", "")).split("_")[-1]
        first = next((g for g in matches if str(g["id"]) == game_id), None)
        if first:

            def sides(match):
                return {
                    frozenset(x["player"]["profile_id"] for x in team)
                    for team in unique[match["id"]]["teams"]
                }

            second = next(
                (
                    g
                    for g in matches[matches.index(first) + 1 :]
                    if g["date"] == first["date"] and sides(g) == sides(first)
                ),
                None,
            )
            if second and first["win"] != second["win"]:
                d["film"] = [first, second]

    for p in d["people"]:
        name = p["name"]
        # Chat downloads can be newer than the last annual summary.
        p.update(person(p["id"], name, games, metrics, reps, chat))
        rows = [r for r in matches if name in r["names"]]
        p["chat"]["coverage"] = sum(chat.get(str(r["id"]), {}).get(name) is not None for r in rows)
        p["samples"] = {}
        for key in ("vlost", "m10", "v15", "kills"):
            valid = []
            for r in rows:
                summary = metrics.get(str(r["id"])) or {}
                values = (summary.get("p", {}).get(str(p["id"])) or {}).get("m") or []
                if len(values) > M.index(key) and values[M.index(key)] is not None:
                    valid.append(r["win"])
            p["samples"][key] = [sum(valid), len(valid) - sum(valid)]
