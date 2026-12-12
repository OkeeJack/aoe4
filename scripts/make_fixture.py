"""Write a synthetic set of AoE4World API responses for testing refresh.py offline.

Usage: python scripts/make_fixture.py OUT_DIR [--games N] [--seed S]
Then:  python scripts/refresh.py --fixture OUT_DIR   (run it in a scratch copy of the repo:
       it rewrites data/*.json)

The responses follow the shapes refresh.py reads: /players/{id}, the paged games list,
and each game's /summary?camelize=true with resources and buildOrder.
"""
import json, math, os, random, sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = sys.argv[1]
N = int(sys.argv[sys.argv.index("--games") + 1]) if "--games" in sys.argv else 420
rng = random.Random(int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 11)
os.makedirs(out, exist_ok=True)
PLAYERS = json.load(open(os.path.join(ROOT, "config.json")))["players"]
MAIN = {"chew": ["french", "french", "french", "mongols"], "Rosemite": ["zhu_xis_legacy", "chinese", "mongols"],
        "jMulla": ["english", "english", "english", "holy_roman_empire"]}
ENEMY = ["english", "french", "mongols", "holy_roman_empire", "rus", "abbasid_dynasty", "delhi_sultanate", "ottomans", "japanese", "order_of_the_dragon"]
MAPS = ["Dry Arabia", "Altai", "Hill and Dale", "Lipany", "Mountain Pass", "Black Forest", "High View", "Golden Heights"]
LANDMARK = {"english": [["council_hall_eng", "westminster_hall_eng"], ["king_s_palace_eng", "white_tower_eng"]],
            "french": [["chamber_of_commerce_fre", "school_of_cavalry_fre"], ["guild_hall_fre", "royal_institute_fre"]]}
OPEN = {"french": [("horseman", 300), ("knight", 420)], "english": [("spearman", 330), ("archer", 340)],
        "mongols": [("horse_archer", 280), ("mangudai", 400)], "zhu_xis_legacy": [], "chinese": [("spearman", 420), ("archer", 430)]}
LATE = ["spearman", "manatarms", "crossbowman", "knight", "mangonel", "springald", "ram", "handcannoneer", "longbowman"]


def dump(path, obj):
    fn = os.path.join(out, path.strip("/").replace("/", "_").replace("?", "_").replace("&", "_").replace("=", "-") + ".json")
    with open(fn, "w") as f:
        json.dump(obj, f)


def summary_player(pid, name, civ, team, win, dur, skill):
    """One player's summary: resources curves, villager build order, units, landmarks, ages."""
    ts = list(range(0, dur + 1, 20))
    k = skill * (1.08 if win else 0.94)
    curve = lambda t, top: round(top * k * (1 - math.exp(-t / 520)) + rng.gauss(0, 15), 1)
    res = {"timestamps": ts, "military": [round(max(0, (t - 240) * 0.9 * k + rng.gauss(0, 20))) for t in ts]}
    for r, top in (("food", 650), ("wood", 520), ("gold", 380), ("stone", 120)):
        res[r + "PerMin"] = [max(0, curve(t, top)) for t in ts]
        res[r + "Gathered"] = [round(sum(res[r + "PerMin"][:i + 1]) / 3) for i in range(len(ts))]
    feudal = int(rng.gauss(300 if civ != "zhu_xis_legacy" else 330, 25) / (k ** .3))
    castle = int(rng.gauss(850, 80) / (k ** .5)) if dur > 900 else None
    vil_fin = sorted([0] * 6 + [int(20 + i * (22 / k) + rng.random() * 6) for i in range(int(min(dur, 1500) / (22 / k)))])
    vil_des = sorted(rng.sample(vil_fin[6:], min(len(vil_fin) - 6, rng.randint(2, 8) if win else rng.randint(6, 18))))
    bo = [{"type": "Unit", "icon": "icons/races/common/units/scout", "finished": [0], "constructed": [], "destroyed": []},
          {"type": "Unit", "icon": "icons/races/common/units/villager", "finished": vil_fin, "constructed": [], "destroyed": vil_des},
          {"type": "Age", "icon": "icons/hud/age/age_display_persistent_2", "finished": [feudal], "constructed": [], "destroyed": []}]
    lms = LANDMARK.get(civ)
    if lms:
        bo.append({"type": "Building", "icon": f"icons/races/{civ}/buildings/building_wonder_age1_{rng.choice(lms[0])}", "constructed": [feudal], "finished": [], "destroyed": []})
        if castle:
            bo.append({"type": "Building", "icon": f"icons/races/{civ}/buildings/building-_landmark_age2_{rng.choice(lms[1])}", "constructed": [castle], "finished": [], "destroyed": []})
    if castle:
        bo.append({"type": "Age", "icon": "icons/hud/age/age_display_persistent_3", "finished": [castle], "constructed": [], "destroyed": []})
    opening = OPEN.get(civ) or []
    if opening and rng.random() < .8:
        for u, t0 in opening:
            n = rng.randint(4, 12)
            bo.append({"type": "Unit", "icon": f"icons/races/common/units/{u}_{rng.randint(1, 2)}", "finished": sorted(t0 + feudal - 300 + rng.randint(0, 400) for _ in range(n)), "constructed": [], "destroyed": []})
    for u in rng.sample(LATE, 3):
        if dur < 700:
            break
        n = rng.randint(3, 25)
        field = {"finished": [], "constructed": []}
        field["constructed" if u == "ram" else "finished"] = sorted(rng.randint(600, dur) for _ in range(n))
        bo.append({"type": "Unit", "icon": f"icons/races/common/units/{u}_{rng.randint(2, 3)}", "destroyed": [], **field})
    for up, t0 in (("wheelbarrow", 330), ("double_broadaxe", 420), ("horticulture", 450), ("specialized_pick", 560), ("textiles", 640), ("survival_techniques", 250)):
        if rng.random() < (.85 if win else .6):
            bo.append({"type": "Upgrade", "icon": f"icons/races/common/upgrades/{up}", "finished": [int(t0 / (k ** .4) + rng.gauss(0, 40))], "constructed": [], "destroyed": []})
    for bd, t0, n in (("mill", 40, 2), ("lumber_camp", 30, 2), ("mining_camp", 150, 2), ("barracks", 320, 2), ("archery_range", 380, 1), ("blacksmith", 420, 1), ("market", 520, 1), ("house", 20, 8)):
        bo.append({"type": "Building", "icon": f"icons/races/common/buildings/{bd}", "constructed": sorted(int(t0 / (k ** .3) + i * 120 + rng.gauss(0, 30)) for i in range(n)), "finished": [], "destroyed": []})
    acts = {"feudalAge": [feudal]}
    if castle:
        acts["castleAge"] = [castle]
    kills = int(rng.gauss(60, 20) * (1.3 if win else .8))
    return {"profileId": pid, "name": name, "civilization": civ, "team": team, "result": "win" if win else "loss",
            "apm": int(rng.gauss(70, 15)), "_stats": {"sqkill": max(0, kills), "sqlost": max(1, int(rng.gauss(60, 20) * (.8 if win else 1.3)))},
            "actions": acts, "resources": res, "buildOrder": bo}


squad_ids = {p["name"]: p["id"] for p in PLAYERS}
skill = {"chew": 1.0, "Rosemite": 0.97, "jMulla": 0.92}
games = {p["id"]: [] for p in PLAYERS}
now = datetime.now(timezone.utc).replace(microsecond=0)
# session start times, working back from last night (~8pm Pacific = 04:00 UTC), until N games are planned
starts, plan, back = [], 0, now.replace(hour=4, minute=0, second=0) - timedelta(days=1 if now.hour >= 4 else 2)
while plan < N:
    k = rng.randint(2, 8)
    starts.append((back + timedelta(minutes=rng.randint(-60, 60)), k))
    plan += k
    back -= timedelta(days=rng.choice([1, 2, 3, 4, 7]))
starts.reverse()
gid, mmr = 300000000, {n: 1200 + 40 * i for i, n in enumerate(squad_ids)}
made = 0
for st, k in starts:
    who = rng.choice([list(squad_ids), list(squad_ids), ["chew", "jMulla"], ["Rosemite", "jMulla"], ["Rosemite"]])
    for _ in range(k):
        if made >= N:
            break
        gid += rng.randint(1, 500)
        made += 1
        size = max(2, len(who)) if len(who) > 1 else rng.choice([2, 3])
        mine = [{"profile_id": squad_ids[n], "name": n, "civilization": rng.choice(MAIN[n]), "mmr": mmr[n]} for n in who]
        mine += [{"profile_id": 900000 + rng.randint(0, 9999), "name": "pug", "civilization": rng.choice(ENEMY), "mmr": int(sum(mmr[n] for n in who) / len(who))} for _ in range(size - len(mine))]
        avg = sum(x["mmr"] for x in mine) / size
        opp = [{"profile_id": 800000 + rng.randint(0, 99999), "name": "opp", "civilization": rng.choice(ENEMY), "mmr": int(rng.gauss(avg, 45))} for _ in range(size)]
        gap = sum(x["mmr"] for x in mine) / size - sum(x["mmr"] for x in opp) / size
        win = rng.random() < 1 / (1 + math.exp(-gap / 70 - 0.15))
        dur = int(rng.uniform(600, 2700))
        res = "win" if win else "loss"
        for x in mine:
            x["result"] = res
        for x in opp:
            x["result"] = "loss" if win else "win"
        g = {"game_id": gid, "started_at": st.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "duration": dur, "map": rng.choice(MAPS),
             "kind": f"rm_{size}v{size}", "season": 8 + (st - starts[0][0]).days // 120,
             "teams": [[{"player": x} for x in mine], [{"player": x} for x in opp]]}
        for n in who:
            games[squad_ids[n]].append(g)
            mmr[n] += 14 if win else -14
        if rng.random() < .85:                       # some games have no summary on AoE4World
            ps = [summary_player(x["profile_id"], x["name"], x["civilization"], 0, win, dur, skill.get(x["name"], 1.0)) for x in mine]
            ps += [summary_player(x["profile_id"], x["name"], x["civilization"], 1, not win, dur, 1.0) for x in opp]
            dump(f"/players/{squad_ids[who[0]]}/games/{gid}/summary?camelize=true", {"gameId": gid, "duration": dur, "winReason": "surrender", "players": ps})
        st += timedelta(seconds=dur + rng.randint(120, 600))

for p in PLAYERS:
    gs = sorted(games[p["id"]], key=lambda g: g["started_at"], reverse=True)
    modes = {}
    for size in (2, 3, 4):
        k = [g for g in gs if g["kind"] == f"rm_{size}v{size}"]
        if k:
            modes[f"rm_{size}v{size}_elo"] = {"rating": mmr[p["name"]], "max_rating": mmr[p["name"]] + 60, "rank": 5000, "games_count": len(k)}
    dump(f"/players/{p['id']}", {"profile_id": p["id"], "name": p["name"], "modes": modes})
    pages = [gs[i:i + 50] for i in range(0, len(gs), 50)] or [[]]
    for i, chunk in enumerate(pages):
        dump(f"/players/{p['id']}/games?leaderboard=rm_team&limit=50&page={i + 1}", {"games": chunk, "next_page": i + 2 if i + 1 < len(pages) else None})
print(f"wrote {made} games to {out}")
