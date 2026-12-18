"""Side-quest stats for Wrapped from full recordings: wrapped_fun.py [year]   writes ~/aoe4-wrapped/data/<year>_fun.json

Per player: the single unit with the most kills (mvp), soldiers and villagers shot by their town centers (tc),
traders lost and who killed them (traders), games where they got the first kill (firstBlood), and the most
houses in one game (houses). Kills count enemy soldiers and villagers only, so scouts, sheep and buildings
don't count. Only ranked games with a recording count; "games" says how many that is for each player.
Friendly fire isn't here: the recordings never credit a kill to a teammate.
"""
import collections as C
import json, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unit_story as us  # noqa: E402

OUT = Path.home() / "aoe4-wrapped/data"
TZ = ZoneInfo(json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())["timezone"])
NAMES = {"manatarms": "Man-at-Arms", "knight_fre": "Royal Knight", "archer_eng": "Archer", "horseman": "Horseman", "crossbowman": "Crossbowman",
         "handcannon": "Handcannoneer", "spearman": "Spearman", "longbowman": "Longbowman", "ribauldequin": "Ribauldequin"}


def unit_name(bp):
    """unit_knight_3_fre -> Royal Knight; unknown blueprints fall back to their first word."""
    parts = bp.removeprefix("unit_").split("_")
    word = parts[0]
    civ = next((x for x in reversed(parts) if len(x) == 3 and not x.isdigit()), "")
    return NAMES.get(f"{word}_{civ}") or NAMES.get(word) or word.replace("-", " ").title()


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    names = [p["name"] for p in json.loads((OUT / f"{year}_wrapped.json").read_text())["people"]]
    games = {}
    for n in names:
        f = OUT / f"{year}_{n}.json"
        for g in json.loads(f.read_text()) if f.exists() else []:
            games[str(g["game_id"])] = g
    new = lambda: dict(games=0, mvp=None, tc=C.Counter(), traders=0, traderBy=C.Counter(), firstBlood=0, firstAt=None, houses=None)  # noqa: E731
    out = {n: new() for n in names}
    for f in sorted(us.RECS.glob(f"{year}*.rlog")):
        gid = f.stem.split("_")[-1]
        if gid not in games:
            continue
        g, meta = us.Game(f), games[gid]
        date = datetime.fromisoformat(meta["started_at"].replace("Z", "+00:00")).astimezone(TZ).strftime("%b %-d")
        where = [meta["map"], date, gid]
        name = {o: p["name"] for o, p in g.P.items()}
        ours = {o for o, n in name.items() if n in out}
        for o in ours:
            out[name[o]]["games"] += 1
        hits, first = C.Counter(), None
        for t, e, vo, ko, killer in sorted(g.kills):
            if e not in g.units or vo not in g.P or ko not in g.P or g.P[vo]["team"] == g.P[ko]["team"]:
                continue
            bp = g.units[e]["bp"]
            if "trade" in bp and vo in ours:
                out[name[vo]]["traders"] += 1
                out[name[vo]]["traderBy"][name[ko]] += 1
            if us.kind(bp, g.units[e]["b"]) not in ("army", "villager"):
                continue
            hits[killer] += 1
            first = first or (t, ko)
            if ko in ours and "town_center" in g.units.get(killer, {}).get("bp", ""):
                out[name[ko]]["tc"]["villager" if "villager" in bp else "army"] += 1
        if first and first[1] in ours:
            r = out[name[first[1]]]
            r["firstBlood"] += 1
            if not r["firstAt"] or first[0] < r["firstAt"][0]:
                r["firstAt"] = [round(first[0])] + where
        for k, n in hits.items():
            u = g.units.get(k)
            o = g.own(k, u["born"]) if u else None
            if not u or u["b"] or o not in ours:
                continue
            r = out[name[o]]
            if not r["mvp"] or n > r["mvp"]["n"]:
                end = g.gone.get(k)
                r["mvp"] = dict(n=n, bp=u["bp"], unit=unit_name(u["bp"]), born=round(u["born"]), died=round(end) if end and end < g.end - 2 else None, map=where[0], date=date, id=gid)
        built = C.Counter(g.own(e, u["born"]) for e, u in g.units.items() if u["b"] and "house" in u["bp"])
        for o in ours:
            r = out[name[o]]
            if built[o] and (not r["houses"] or built[o] > r["houses"][0]):
                r["houses"] = [built[o]] + where
    (OUT / f"{year}_fun.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    for n, r in out.items():
        print(n, json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
