"""Turn an AoE4 replay into one standalone play-by-play page (map playback, key moments, charts, build orders).

Usage: replay_report.py [replay.rec] [-o out.html]     default: newest replay in ~/aoe4-replays
       replay_report.py --all                        a page for every replay there, and an index

A replay holds the players' orders, not unit positions or fight results. Army, villager and gather-rate numbers come
from the AoE4World summary already stored in data/, and only when this game is in there.
"""
import html, json, math, sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "vendor"))
import recfile  # noqa: E402

REPLAYS = Path.home() / "aoe4-replays"
NAMES = json.loads((ROOT / "scripts/vendor/names.json").read_text())
COMBAT = {0x16, 0x43, 0x47}                  # forced attack, attack, attack-move
PASSIVE = {0x99, 0x9A}                       # camera and visibility records, sent without the player doing anything
CIVS = {"templar": "knights_templar", "hre": "holy_roman_empire", "abbasid": "abbasid_dynasty", "sultanate": "delhi_sultanate"}
FIGHT_GAP, FIGHT_DIST, FIGHT_MIN = 20, 55, 8     # seconds, map units, orders
BASE_DIST = 75                               # map units from the middle of a base that still count as that base
NEAR_DIST = 130                              # and as near it
VIL_TIME = 20                                # seconds to train a villager


def clock(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def civ_name(c):
    return " ".join(w if w in ("of", "the") else w.capitalize() for w in c.split("_"))


def ground(cam):
    """Point on flat ground at the centre of a camera's view."""
    w, x, y, z = cam.rot
    fx, fy, fz = 2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)
    if fy > -1e-3:
        return None
    k = cam.eye[1] / -fy
    return (cam.eye[0] + fx * k, cam.eye[2] + fz * k) if 0 < k < 400 else None


def find_summary(rep, path):
    """Stored stats for this game: by the game id ending the file name (fetch_replays.py puts it there), else matched
    on start time and civs among the last 10 games. None when it isn't stored."""
    gid = path.stem.rsplit("_", 1)[-1]
    if gid.isdigit() and len(gid) >= 7:
        try:
            recent = {str(g["id"]): g for g in json.loads((ROOT / "data/details.json").read_text())["recent"]}
            m = json.loads((ROOT / "data/game_metrics.json").read_text()).get(gid) or {}
        except (OSError, ValueError, KeyError):
            return None, None
        ids = {str(p["id"]) for p in json.loads((ROOT / "config.json").read_text())["players"]}
        res = next((p.get("res") for pid, p in (m.get("p") or {}).items() if pid in ids), None)
        return recent.get(gid) or {"id": int(gid), "win": None if res is None else int(res == "win")}, m if m.get("p") else None
    try:
        when = datetime.strptime(rep.date.replace(" ", " ").strip(), "%m/%d/%Y %I:%M %p")
        recent = json.loads((ROOT / "data/details.json").read_text())["recent"]
        metrics = json.loads((ROOT / "data/game_metrics.json").read_text())
    except (OSError, ValueError, KeyError):
        return None, None
    civs = Counter(CIVS.get(p.civ, p.civ) for p in rep.players)
    for g in recent:
        at = datetime.strptime(f"{g['date']} {g['t']}", "%Y-%m-%d %H:%M")
        m = metrics.get(str(g["id"])) or {}
        if abs((at - when).total_seconds()) <= 300 and Counter(p["civ"] for p in (m.get("p") or {}).values()) == civs:
            return g, m
    return None, None


def villager_gaps(times):
    """Stretches when the Town Center's villager queue was empty, per producing building, first 10 minutes."""
    gaps = []
    for ts in times.values():
        busy = None
        for t in sorted(ts):
            if t > 600:
                break
            if busy is not None and t - busy >= 10:
                gaps.append((busy, t))
            busy = max(busy or t, t) + VIL_TIME
    return sorted(gaps)


def fights(orders, players):
    """Group attack orders that are close in time and place."""
    open_, done = [], []
    for t, pid, x, z in orders:
        done += [f for f in open_ if t - f["t1"] > FIGHT_GAP]
        open_ = [f for f in open_ if t - f["t1"] <= FIGHT_GAP]
        near = [f for f in open_ if math.dist((x, z), (f["x"], f["z"])) <= FIGHT_DIST]
        if near:
            f = min(near, key=lambda f: math.dist((x, z), (f["x"], f["z"])))
            n = sum(f["by"].values())
            f["x"], f["z"] = (f["x"] * n + x) / (n + 1), (f["z"] * n + z) / (n + 1)
            f["t1"] = t
            f["by"][pid] += 1
        else:
            open_.append({"t0": t, "t1": t, "x": x, "z": z, "by": Counter({pid: 1})})
    out = [f for f in done + open_ if sum(f["by"].values()) >= FIGHT_MIN]
    return sorted(out, key=lambda f: f["t0"])


def build(path):
    rep = recfile.load(path)
    dur = rep.duration_seconds
    game, summ = find_summary(rep, path)
    by_civ = defaultdict(list)
    for pid, p in ((summ or {}).get("p") or {}).items():
        by_civ[(p["civ"])].append(p)
    squad = {p["name"] for p in json.loads((ROOT / "config.json").read_text())["players"]}
    ours = next((p.team for p in rep.players if p.name in squad), rep.players[0].team)

    plist = sorted(rep.players, key=lambda p: (p.team != ours, p.slot))
    idx = {p.pid: i for i, p in enumerate(plist)}
    players = []
    for p in plist:
        civ = CIVS.get(p.civ, p.civ)
        # two players on the same civ can't be told apart in the stored summary, so neither gets its numbers
        s = by_civ[civ][0] if len(by_civ[civ]) == 1 else None
        players.append({"name": p.name, "civ": civ_name(civ), "ours": p.team == ours, "squad": p.name in squad, "s": s})

    cams, cam_pts, look = defaultdict(list), [], [0.0, 0.0]
    for c in rep.cameras():
        if c.pid in idx:
            w, x, y, z = c.rot
            look[0] += 2 * (x * z + w * y)
            look[1] += 1 - 2 * (x * x + y * y)
            g = ground(c)
            if g:
                cams[c.pid].append((c.tick / 8, *g))
    for pid, rows in cams.items():
        rows.sort()
        last = -9
        for t, x, z in rows:
            if t - last >= 1:
                cam_pts.append([round(t), idx[pid], round(x), round(z)])
                last = t

    moves, combat, last_order, acts = [], [], {}, defaultdict(Counter)
    cam_i = Counter()
    for tick, pid, typ, _q, n, _rk, pos in rep.orders():
        if pid not in idx or typ in PASSIVE:
            continue
        t = tick / 8
        last_order[pid] = t
        rows = cams[pid]
        while cam_i[pid] + 1 < len(rows) and rows[cam_i[pid] + 1][0] <= t:
            cam_i[pid] += 1
        if typ in COMBAT:
            # an attack order names its target but not where it is, so use what the player was looking at
            at = pos or (rows[cam_i[pid]][1:] if rows else None)
            acts[pid][int(t // 60)] += 1
            if at:
                combat.append((t, pid, *at))
                moves.append([round(t, 1), idx[pid], round(at[0]), round(at[1]), 1])
        elif typ == 0x3E and pos:
            moves.append([round(t, 1), idx[pid], round(pos[0]), round(pos[1]), 0])

    builds, orders, vil = [], [[] for _ in players], [defaultdict(list) for _ in players]
    unknown = Counter()
    prod = {}
    for tk in rep.ticks():                                  # producing building of each train order
        for _h, payload in tk.blocks:
            for c in recfile.block_commands(payload):
                if len(c) >= 35 and c[2] == 0x03:
                    prod.setdefault((tk.tick, c[3] & 0x7F), []).append(c[25:28].hex())
    for c in rep.commands():
        if c.pid not in idx:
            continue
        i = idx[c.pid]
        info = NAMES.get(str(c.pbgid))
        if not info:
            unknown[c.kind] += 1
        name = info[1] if info else "Wall" if c.kind == "build" else "Unknown"
        orders[i].append([round(c.time), c.kind[0], name])
        if c.kind == "build" and c.pos:
            builds.append([round(c.time, 1), i, round(c.pos[0]), round(c.pos[1]), name, 1 if info and len(info) > 3 else 0])
        if c.kind == "train" and name == "Villager":
            q = prod.get((c.tick, c.pid))
            vil[i][q.pop(0) if q else ""].append(c.time)

    # ---- key moments
    mom = []

    def add(t, title, text, x=None, z=None, who=None, big=0):
        mom.append({"t": round(max(0, t)), "title": title, "text": text, "x": x, "z": z, "who": who, "big": big})

    for i, p in enumerate(players):
        s = p["s"]
        if s:
            for k, age in ((0, "Feudal"), (1, "Castle"), (2, "Imperial")):
                if s["m"][k]:
                    add(s["m"][k], f"{p['name']} reaches {age} Age", p["civ"], who=i)
            cm, cv, vd = s["cm"], s["cv"], s["vd"] or []
            m = 1
            while m < len(vd):
                if vd[m] >= 3:
                    e = m
                    while e + 1 < len(vd) and vd[e + 1] >= 3:
                        e += 1
                    n = sum(vd[m:e + 1])
                    span = f"between {m}:00 and {e + 1}:00"
                    left = f", leaving {cv[e + 1]}" if e + 1 < len(cv) and cv[e + 1] else ""
                    gone = (" Some may have been removed when they were defeated."
                            if not left and dur - last_order.get(plist[i].pid, dur) > 60 else "")
                    add(m * 60, f"{p['name']} loses {n} villagers", f"{span.capitalize()}{left}.{gone}", who=i, big=n >= 8)
                    m = e
                m += 1
            for m in range(5, len(cm) - 1):
                a, b = cm[m], cm[m + 1]
                if a and b is not None and a - b >= 200 and b <= a * .75 and (m + 1) * 60 <= dur:
                    add(m * 60, f"{p['name']}'s army is cut down", f"Military score falls from {a:,} to {b:,} in a minute.", who=i, big=a - b >= 350)
    # a player's base is the middle of their first few buildings
    homes = {}
    for i in range(len(players)):
        own = [b for b in builds if b[1] == i][:6]
        if own:
            homes[i] = (sorted(b[2] for b in own)[len(own) // 2], sorted(b[3] for b in own)[len(own) // 2])
    for f in fights(sorted(combat), players):
        sides = [sum(n for pid, n in f["by"].items() if players[idx[pid]]["ours"] == o) for o in (True, False)]
        names = [players[idx[pid]]["name"] for pid, _ in f["by"].most_common()]
        n = sum(sides)
        both = min(sides) >= 3
        near = min(homes, key=lambda i: math.dist(homes[i], (f["x"], f["z"])), default=None)
        far = math.dist(homes[near], (f["x"], f["z"])) if near is not None else 1e9
        where = f" {'at' if far <= BASE_DIST else 'near'} {players[near]['name']}'s base" if far <= NEAR_DIST else ""
        if far > BASE_DIST:
            near = None
        if both:
            title = "Fight" + (where or " in the open")
        else:
            # one side only: hunting and target practice look the same as raids, so keep it only at an enemy base
            atk = sides[0] >= sides[1]
            if near is None or players[near]["ours"] == atk:
                continue
            names = [x for x in names if any(q["name"] == x and q["ours"] == atk for q in players)]
            title = f"{' and '.join(names[:2])} attack{'' if len(names) > 1 else 's'} {players[near]['name']}'s base"
        text = ", ".join(f"{players[idx[pid]]['name']} {c}" for pid, c in f["by"].most_common())
        add(f["t0"], title, f"{clock(f['t0'])}–{clock(f['t1'])}. Attack orders: {text}.", round(f["x"]), round(f["z"]), big=both and n >= 30)
    for pid, t in last_order.items():
        if dur - t > 60:
            add(t, f"{players[idx[pid]]['name']} is out", "Gives no more orders from here to the end of the game.", who=idx[pid], big=1)
    mom.sort(key=lambda m: m["t"])

    # ---- notes on squad players
    notes = []
    LAB = {"feudal": ("Feudal Age", -1, clock), "castle": ("Castle Age", -1, clock), "v10": ("Villagers at 10 min", 1, None),
           "r10": ("Gather rate at 10 min", 1, None), "m15": ("Military score at 15 min", 1, None), "vl15": ("Villagers lost by 15 min", -1, None)}
    for i, p in enumerate(players):
        if not p["squad"]:
            continue
        rows = []
        for k, v, ref, _z in (((game or {}).get("players") or {}).get(p["name"]) or {}).get("stats", []):
            if k in LAB and v is not None and ref is not None:
                lab, sign, f = LAB[k]
                f = f or (lambda x: f"{round(x):,}")
                rows.append([lab, f(v), f(ref), 0 if f(v) == f(ref) else 1 if (v - ref) * sign > 0 else -1])
        text = []
        gaps = villager_gaps(vil[i])
        if gaps:
            a, b = max(gaps, key=lambda g: g[1] - g[0])
            text.append(f"Villager queue ran dry for about {round(sum(y - x for x, y in gaps))}s in the first 10 minutes; "
                        f"the longest gap was {clock(a)} to {clock(b)}.")
        s = p["s"]
        if s:
            cr = s["cr"]
            m, n = 6, 0
            while m < len(cr) - 1:
                a, b = cr[m], cr[m + 1]
                if a and b and b <= a * .65 and a - b >= 300 and (m + 1) * 60 <= dur:
                    back = next((j for j in range(m + 2, len(cr)) if cr[j] and cr[j] >= a * .9), None)
                    text.append(f"Gather rate dropped from {a:,} to {b:,} a minute at {m + 1}:00"
                                + (f" and took until {back}:00 to recover." if back else " and did not recover in the first 25 minutes."))
                    m = back or len(cr)
                m += 1
        notes.append({"p": i, "rows": rows, "text": text})

    xs = [abs(v) for b in builds for v in b[2:4]] + [abs(v) for m in moves for v in m[2:4]]
    layout = rep.map.layout.replace("_", " ").title() if rep.map else ""
    for pid, c in acts.items():
        players[idx[pid]]["atk"] = [c.get(m, 0) for m in range(int(dur // 60) + 1)]
    for p in players:
        s = p.pop("s")
        if s:
            n = min(len(s["cv"]), int(dur // 60) + 1)
            p["curve"] = {"army": s["cm"][:n], "vil": s["cv"][:n], "gather": s["cr"][:n]}
    return {"map": (game or {}).get("map") or layout, "date": rep.date, "dur": round(dur), "half": max(xs + [100]) + 8,
            "win": (game or {}).get("win"), "how": (summ or {}).get("wr"), "id": (game or {}).get("id"), "players": players,
            "builds": builds, "moves": moves, "cams": sorted(cam_pts), "orders": orders, "moments": mom, "notes": notes,
            "build": rep.version, "yaw": round(math.atan2(look[0], look[1]), 3)}, unknown      # yaw: the way players look, drawn as up


def build_all():
    """A page for every replay in REPLAYS, and index.html listing them."""
    tpl, rows, bad = (ROOT / "replay-template.html").read_text(), [], 0
    for path in sorted(REPLAYS.glob("*.rec"), reverse=True):
        try:
            d, _ = build(path)
        except Exception as e:
            bad += 1
            print(f"{path.name}: {type(e).__name__}: {e}")
            continue
        path.with_suffix(".html").write_text(tpl.replace("/*DATA*/null", json.dumps(d, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")))
        side = [", ".join(f"{html.escape(p['name'])} ({p['civ']})" for p in d["players"] if p["ours"] == o) for o in (True, False)]
        viewer = Path.home() / "aoe4-replay-viewer/viewer"
        battle = (f'<a href="file://{viewer}/index.html#{path.stem}">Battle viewer</a>'
                  if (viewer / "data" / f"{path.stem}.js").exists() else "")
        win = "" if d["win"] is None else "Won" if d["win"] else "Lost"
        rows.append(f'<tr><td>{path.stem[:10]}<td><a href="{path.stem}.html">{html.escape(d["map"])}</a><td>{win}<td>{clock(d["dur"])}'
                    f'<td>{side[0]}<td>{side[1]}<td>{"Yes" if any(p.get("curve") for p in d["players"]) else ""}<td>{battle}')
    style = ("body{font:15px/1.5 system-ui;margin:24px;color-scheme:light dark}table{border-collapse:collapse}"
             "td,th{text-align:left;padding:6px 14px 6px 0;border-bottom:1px solid #8884;vertical-align:top}input{font:inherit;padding:6px 10px;width:280px}")
    (REPLAYS / "index.html").write_text(
        f'<!DOCTYPE html><meta charset="utf-8"><title>Past games</title><style>{style}</style><h1>{len(rows)} past games</h1>'
        '<p><input placeholder="Filter by map, player or civ" aria-label="Filter" oninput="for(const r of document.querySelectorAll(\'tbody tr\'))'
        'r.hidden=!r.textContent.toLowerCase().includes(this.value.toLowerCase())"></p>'
        "<table><thead><tr><th>Date<th>Map<th>Result<th>Length<th>Your team<th>Opponents<th>Charts<th></thead><tbody>" + "\n".join(rows) + "</table>")
    print(f"{len(rows)} pages, {bad} failed, index at {REPLAYS / 'index.html'}")


def main():
    args = sys.argv[1:]
    if args == ["--all"]:
        return build_all()
    out = None
    if "-o" in args:
        i = args.index("-o")
        out = Path(args[i + 1])
        del args[i:i + 2]
    path = Path(args[0]) if args else max(REPLAYS.glob("*.rec"), key=lambda p: p.stat().st_mtime, default=None)
    if not path:
        sys.exit(f"no replays in {REPLAYS}")
    data, unknown = build(path)
    if out and out.suffix == ".data":
        out.write_text(json.dumps(data))
        return
    out = out or path.with_suffix(".html")
    blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")
    out.write_text((ROOT / "replay-template.html").read_text().replace("/*DATA*/null", blob))
    print(f"wrote {out} ({out.stat().st_size // 1024} KB), {len(data['moments'])} moments, "
          f"summary {'matched' if data['id'] else 'not found'}, unnamed orders {dict(unknown)}")


if __name__ == "__main__":
    main()
