"""Work out each regular's year from the files wrapped_fetch.py and wrapped_replays.py saved.

Usage: wrapped_stats.py [year]   writes ~/aoe4-wrapped/data/<year>_wrapped.json

Ranked team games only. Results, maps, civs and ratings cover every game. Units, orders and camera travel come from
the saved replays, and kills, villager losses and economy from the detailed summaries; both cover fewer games, so
every such number is stored with the games it covers.
"""
import json, statistics as S, sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
D = Path.home() / "aoe4-wrapped/data"
CFG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CFG["timezone"])
NOT_ARMY = {
    "Villager",
    "Mounted Villager",
    "Trader",
    "Reindeer Trader",
    "Trade Ship",
    "Fishing Boat",
    "Transport Ship",
    "Scout",
    "Imperial Official",
    "Worker Elephant",
    "King",
    "Unknown",
}
REGULAR = 20  # games with the squad in the year that make somebody a regular
BREAK = 60  # minutes without a game that end a session
M = [
    "feudal",
    "castle",
    "imperial",
    "v5",
    "v10",
    "v15",
    "v20",
    "r10",
    "r15",
    "g10",
    "g15",
    "m10",
    "m15",
    "apm",
    "kd",
    "vlost",
    "kills",
]
ATTACK = ("SCMD_Attack", "SCMD_AttackMove", "CMD_AttackForced")


def wl(rows):
    return [len(rows), sum(r["win"] for r in rows)]


def table(rows, key):
    out = defaultdict(list)
    for r in rows:
        for k in key(r) if isinstance(key(r), (list, set)) else [key(r)]:
            out[k].append(r)
    return sorted(([k, *wl(v)] for k, v in out.items()), key=lambda x: (-x[1], -x[2]))


def ref(r, **kw):
    return {
        "id": r["id"],
        "said": [x[:2] for x in r["chat"]],
        "date": r["t"].strftime("%b %-d"),
        "map": r["map"],
        "civ": r["civ"],
        "win": r["win"],
        "dur": r["dur"],
        "kind": r["kind"],
        "with": r["mates"],
        "foes": r["foes"],
        "replay": r["file"],
        **kw,
    }


def streaks(rows):
    best = {True: [], False: []}
    run = []
    for r in rows:
        run = run + [r] if run and run[-1]["win"] == r["win"] else [r]
        if len(run) > len(best[r["win"]]):
            best[r["win"]] = run
    return {
        k: {"n": len(v), "from": v[0]["t"].strftime("%b %-d"), "to": v[-1]["t"].strftime("%b %-d")}
        for k, v in (("win", best[True]), ("loss", best[False]))
        if v
    }


def sessions(rows):
    out = []
    for r in rows:
        if out and (r["t"] - out[-1][-1]["end"]) < timedelta(minutes=BREAK):
            out[-1].append(r)
        else:
            out.append([r])
    return out


def person(pid, name, games, metrics, reps, chat):
    rows = []
    for g in games:
        side = next(
            (i for i, t in enumerate(g["teams"]) if any(x["player"]["profile_id"] == pid for x in t)), None
        )
        if side is None:
            continue
        us, them = [x["player"] for x in g["teams"][side]], [x["player"] for x in g["teams"][1 - side]]
        me = next(x for x in us if x["profile_id"] == pid)
        if me["result"] not in ("win", "loss"):
            continue
        avg = lambda ps: S.mean([p["mmr"] for p in ps if p["mmr"]] or [0])
        t = datetime.fromisoformat(g["started_at"].replace("Z", "+00:00")).astimezone(TZ)
        m = (metrics.get(str(g["game_id"])) or {}).get("p") or {}
        rep = reps.get(str(g["game_id"]))
        rp = None
        if rep:
            # a player's name can change during the year, so fall back to the only player no listed name matches
            listed = {x["player"]["name"] for tm in g["teams"] for x in tm}
            rp = rep["players"].get(me["name"]) or rep["players"].get(name)
            if not rp:
                left = [v for k, v in rep["players"].items() if k not in listed]
                rp = left[0] if len(left) == 1 else None
        rows.append(
            {
                "id": g["game_id"],
                "t": t,
                "end": t + timedelta(seconds=g["duration"] or 0),
                "dur": g["duration"] or 0,
                "win": me["result"] == "win",
                "map": g["map"],
                "kind": g["kind"][3:],
                "civ": me["civilization"],
                "mmr": me["mmr"],
                "diff": me["mmr_diff"],
                "gap": round(avg(them) - avg(us)),
                "mates": [x["name"] for x in us if x is not me],
                "foes": [x["name"] for x in them],
                "foeciv": {x["civilization"] for x in them},
                "m": dict(zip(M, m[str(pid)]["m"])) if str(pid) in m else None,
                "raw": m.get(str(pid)),
                "all": m,
                "rp": rp,
                "file": rep["file"] if rep else None,
                "chat": (chat.get(str(g["game_id"])) or {}).get(name) or [],
                "gifts": rep["gifts"] if rep else [],
                "rdur": rep["dur"] if rep else None,
                "as": me["name"],
            }
        )
    rows.sort(key=lambda r: r["t"])
    won, lost = [r for r in rows if r["win"]], [r for r in rows if not r["win"]]
    o = {
        "name": name,
        "id": pid,
        "games": wl(rows),
        "hours": round(sum(r["dur"] for r in rows) / 3600, 1),
        "days": len({r["t"].date() for r in rows}),
        "first": rows[0]["t"].strftime("%b %-d"),
        "last": rows[-1]["t"].strftime("%b %-d"),
        "civ": table(rows, lambda r: r["civ"]),
        "map": table(rows, lambda r: r["map"]),
        "kind": table(rows, lambda r: r["kind"]),
        "mates": table(rows, lambda r: r["mates"])[:6],
        "foeciv": table(rows, lambda r: r["foeciv"]),
        "month": [[m, *wl([r for r in rows if r["t"].month == m])] for m in range(1, 13)],
        "dow": [[d, *wl([r for r in rows if r["t"].weekday() == d])] for d in range(7)],
        "hour": [[h, *wl([r for r in rows if r["t"].hour == h])] for h in range(24)],
        "streak": streaks(rows),
        "longest": ref(max(rows, key=lambda r: r["dur"])),
        "mmr": {
            k: [[r["t"].strftime("%Y-%m-%d"), r["mmr"]] for r in rows if r["kind"] == k and r["mmr"]]
            for k in ("2v2", "3v3", "4v4")
        },
    }
    ses = sessions(rows)
    big = max(ses, key=len)
    o["session"] = {
        "n": len(big),
        "wins": sum(r["win"] for r in big),
        "date": big[0]["t"].strftime("%b %-d"),
        "hours": round((big[-1]["end"] - big[0]["t"]).total_seconds() / 3600, 1),
        "count": len(ses),
    }
    if won:
        o["upset"] = ref(max(won, key=lambda r: r["gap"]), gap=max(r["gap"] for r in won))
    if lost:
        o["choke"] = ref(min(lost, key=lambda r: r["gap"]), gap=-min(r["gap"] for r in lost))
    o["quick"] = {}
    for key, results in (("win", won), ("loss", lost)):
        real = [r for r in results if r["dur"] > 300]
        if real:
            o["quick"][key] = ref(min(real, key=lambda r: r["dur"]))
    talk = [r for r in rows if r["chat"]]
    gg = [
        (r, t)
        for r in talk
        for t in [max((t for t, m, *_ in r["chat"] if m.lower().strip(" .!").startswith("gg")), default=None)]
        if t is not None
    ]
    early = [r["rdur"] - t for r, t in gg if r["rdur"]]
    o["chat"] = {
        "games": [ref(r) for r in talk],
        "lines": sum(len(r["chat"]) for r in talk),
        "words": sum(len(m.split()) for r in talk for _, m, *_ in r["chat"]),
        "wl": wl(talk),
        "gg": wl([r for r, _ in gg]),
        "ggEarly": round(S.median(early)) if early else None,
    }
    sent, got = Counter(), Counter()
    for r in rows:
        for _, a, b, v in r["gifts"]:
            if a == r["as"]:
                sent[b] += sum(v)
            elif b == r["as"]:
                got[a] += sum(v)
    o["gifts"] = {"sent": sent.most_common(), "got": got.most_common()}

    rp = [r for r in rows if r["rp"]]
    units, blds = Counter(), Counter()
    for r in rp:
        units.update(r["rp"]["train"])
        blds.update(r["rp"]["build"])
    vil = units.pop("Villager", 0)
    other = {k: units.pop(k) for k in list(units) if k in NOT_ARMY}
    hrs = sum(r["rp"].get("last", 0) for r in rp) / 3600
    busy = max(rp, default=None, key=lambda r: max(r["rp"]["minutes"].values(), default=0))
    o["replay"] = {
        "games": len(rp),
        "villagers": vil,
        "army": sum(units.values()),
        "units": units.most_common(12),
        "other": other,
        "buildings": blds.most_common(12),
        "orders": sum(r["rp"]["orders"] for r in rp),
        "perMin": round(sum(r["rp"]["orders"] for r in rp) / hrs / 60, 1) if hrs else 0,
        "attacks": sum(r["rp"]["kinds"].get(k, 0) for r in rp for k in ATTACK),
        "cam": round(sum(r["rp"]["cam"] for r in rp) / 1000),
        "cancel": sum(r["rp"]["kinds"].get("CMD_CancelProduction", 0) for r in rp),
        "busy": ref(busy, n=max(busy["rp"]["minutes"].values(), default=0)) if busy else None,
    }

    dm = [r for r in rows if r["m"]]
    med = lambda k, rs: (lambda v: round(S.median(v)) if len(v) >= 5 else None)(
        [r["m"][k] for r in rs if r["m"].get(k) is not None]
    )
    have = lambda k: [r for r in dm if r["m"].get(k) is not None]
    o["detail"] = {
        "games": len(dm),
        "med": {
            k: [med(k, dm), med(k, [r for r in dm if r["win"]]), med(k, [r for r in dm if not r["win"]])]
            for k in ("feudal", "castle", "v10", "v15", "r10", "m10", "vlost", "kills", "apm")
        },
    }
    if dm:
        kills, vl, kd = (
            have("kills"),
            have("vlost"),
            [r for r in have("kd") if r["m"]["kills"] and r["m"]["kills"] >= 20],
        )
        o["detail"].update(
            kills=sum(r["m"]["kills"] for r in kills),
            vlost=sum(r["m"]["vlost"] for r in vl),
            bestKills=ref(max(kills, key=lambda r: r["m"]["kills"]), n=max(r["m"]["kills"] for r in kills))
            if kills
            else None,
            bestKd=ref(max(kd, key=lambda r: r["m"]["kd"]), n=max(r["m"]["kd"] for r in kd)) if kd else None,
            worstVlost=ref(max(vl, key=lambda r: r["m"]["vlost"]), n=max(r["m"]["vlost"] for r in vl))
            if vl
            else None,
        )
        # share of games where this player led everybody in the lobby
        lead = {}
        for k in ("kills", "v10", "r10", "m10", "feudal", "apm", "kd", "castle"):
            n = w = 0
            for r in have(k):
                v = [
                    x["m"][M.index(k)]
                    for x in r["all"].values()
                    if len(x["m"]) > M.index(k) and x["m"][M.index(k)] is not None
                ]
                if len(v) == len(r["all"]):
                    n += 1
                    w += r["m"][k] == (min(v) if k in ("feudal", "castle") else max(v))
            lead[k] = [n, w]
        o["detail"]["lead"] = lead
        swing = []
        for r in dm:
            t = {}
            for x in r["all"].values():
                t.setdefault(x["team"], []).append(x["cm"])
            if len(t) == 2:
                u, v = (
                    ([sum(c) if None not in c else None for c in zip(*t[k])])
                    for k in (r["raw"]["team"], 1 - r["raw"]["team"])
                )
                pts = [
                    (b - a, i, a, b)
                    for i, (a, b) in enumerate(zip(u, v))
                    if i >= 8 and a is not None and b is not None
                ]
                if pts:
                    swing.append((r, max(pts), min(pts)))
        back = [x for x in swing if x[0]["win"] and x[1][0] > 0]
        thrown = [x for x in swing if not x[0]["win"] and x[2][0] < 0]
        # compare sides as a ratio, so a late-game difference doesn't swamp an early one
        ratio = lambda p: p[3] / max(p[2], 50)
        if back:
            r, p, _ = max(back, key=lambda x: ratio(x[1]))
            o["comeback"] = ref(r, minute=p[1], us=p[2], them=p[3])
        if thrown:
            r, _, p = min(thrown, key=lambda x: ratio(x[2]))
            o["thrown"] = ref(r, minute=p[1], us=p[2], them=p[3])
    return o


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    games = {}
    for p in CFG["players"]:
        games.update({g["game_id"]: g for g in json.loads((D / f"{year}_{p['name']}.json").read_text())})
    games = sorted(games.values(), key=lambda g: g["started_at"])
    metrics = json.loads((ROOT / "data/game_metrics.json").read_text())
    if not games:
        sys.exit("No ranked team games for this year")
    replay_file = D / f"{year}_replays.json"
    reps = json.loads(replay_file.read_text()) if replay_file.exists() else {}

    cf = D / f"{year}_chat.json"
    chat = json.loads(cf.read_text()) if cf.exists() else {}

    squad = {p["id"]: p["name"] for p in CFG["players"]}
    mates = Counter()
    names = {}
    for g in games:
        for t in g["teams"]:
            if any(x["player"]["profile_id"] in squad for x in t):
                for x in t:
                    mates[x["player"]["profile_id"]] += 1
                    names[x["player"]["profile_id"]] = x["player"]["name"]
    # anyone given a title in wrapped/<year>_copy.json gets a year too, however few games they played
    copy = ROOT / f"wrapped/{year}_copy.json"
    invited = set(json.loads(copy.read_text())) if copy.exists() else set()
    regular = {pid for pid, n in mates.items() if pid in squad or n >= REGULAR}
    people = [
        (pid, squad.get(pid, names[pid]))
        for pid, n in mates.most_common()
        if pid in regular or names[pid] in invited
    ]
    out = {
        "year": year,
        "through": games[-1]["started_at"][:10],
        "people": [person(pid, n, games, metrics, reps, chat) for pid, n in people],
    }

    for p in out["people"]:
        p["guest"] = p["id"] not in regular
    ids = regular
    rows = []
    for g in games:
        for t in g["teams"]:
            here = [x["player"] for x in t if x["player"]["profile_id"] in ids]
            if here and here[0]["result"] in ("win", "loss"):
                rows.append(
                    {
                        "win": here[0]["result"] == "win",
                        "map": g["map"],
                        "kind": g["kind"][3:],
                        "n": len(here),
                        "dur": g["duration"] or 0,
                        "foeciv": {x["player"]["civilization"] for o in g["teams"] if o is not t for x in o},
                        "line": " + ".join(sorted((names[p["profile_id"]] for p in here), key=str.lower)),
                    }
                )
    out["squad"] = {
        "games": wl(rows),
        "hours": round(sum(r["dur"] for r in rows) / 3600, 1),
        "lineup": table(rows, lambda r: r["line"]),
        "map": table(rows, lambda r: r["map"]),
        "kind": table(rows, lambda r: r["kind"]),
        "foeciv": table(rows, lambda r: r["foeciv"]),
    }
    (D / f"{year}_wrapped.json").write_text(json.dumps(out, default=str))
    print(D / f"{year}_wrapped.json")


if __name__ == "__main__":
    main()
