"""Save each squad player's ranked team games for one year to ~/aoe4-wrapped/data/<year>_<name>.json.

Usage: wrapped_fetch.py [year]        (public AoE4World API, one request every two seconds)
"""
import json, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "aoe4-wrapped/data"
API = "https://aoe4world.com/api/v0"


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    OUT.mkdir(parents=True, exist_ok=True)
    for p in json.loads((ROOT / "config.json").read_text())["players"]:
        games, page = {}, 1
        while page < 60:
            url = f"{API}/players/{p['id']}/games?leaderboard=rm_team&limit=50&page={page}&since={year}-01-01"
            req = urllib.request.Request(url, headers={"User-Agent": "aoe4-squad-stats"})
            j = json.load(urllib.request.urlopen(req, timeout=60))
            got = j.get("games") or []
            games.update({g["game_id"]: g for g in got if g["started_at"][:4] == year})
            if not j.get("next_page") or not got or min(g["started_at"][:4] for g in got) < year:
                break
            page += 1
            time.sleep(2)
        (OUT / f"{year}_{p['name']}.json").write_text(
            json.dumps(sorted(games.values(), key=lambda g: g["started_at"]))
        )
        print(p["name"], len(games), "games", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
