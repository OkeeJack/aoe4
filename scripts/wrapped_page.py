"""Build the Wrapped page: wrapped_page.py [year]   writes ~/aoe4-wrapped/<year>.html

Add --plus after the year for an interactive <year>-plus.html using the local replay and game data.
Add --public for <year>-public.html, safe for the open web: only the chat quoted on the slides stays in the file.
For 2026 --public also writes wrapped.html at the repo root, which the squad site serves.
The written part is wrapped/<year>_copy.json in the repo; chat quotes stay private in ~/aoe4-wrapped/data/<year>_quotes.json.
Needs data/<year>_wrapped.json (wrapped_stats.py) and optionally data/<year>_copy.json (each person's title, quotes and colors).
Without ~/aoe4-wrapped/data (a fresh clone), it rebuilds the public page from wrapped/data/<year>_public.json, which every
--public build saves: edit wrapped-template.html or wrapped/<year>_copy.json, then run wrapped_page.py <year>.
A clip named clips/<year>_<player>_<slot>.mp4 shows up on its slide by itself. Slots: kills, kd, comeback, upset,
villagers, quick, long.
"""
import base64, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "aoe4-wrapped"


def load_copy(year):
    """The written part: wrapped/<year>_copy.json in the repo, plus chat quotes from the private ~/aoe4-wrapped/data/<year>_quotes.json."""
    f = ROOT / f"wrapped/{year}_copy.json"
    if not f.exists():
        f = OUT / f"data/{year}_copy.json"  # older years kept everything outside the repo
    custom = json.loads(f.read_text()) if f.exists() else {}
    quotes = OUT / f"data/{year}_quotes.json"
    for name, q in (json.loads(quotes.read_text()) if quotes.exists() else {}).items():
        custom.setdefault(name, {})["quotes"] = q
    return custom


def guest_games(year, pid):
    """Every game a guest played alongside a regular, oldest first, from the regulars' game lists."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(json.loads((ROOT / "config.json").read_text())["timezone"])
    seen = {}
    for f in sorted((OUT / "data").glob(f"{year}_*.json")):
        try:
            games = json.loads(f.read_text())
        except ValueError:
            continue
        if not isinstance(games, list):
            continue
        for g in games:
            if not isinstance(g, dict) or "teams" not in g or g["game_id"] in seen:
                continue
            for team in g["teams"]:
                me = [x["player"] for x in team if x["player"]["profile_id"] == pid]
                if me:
                    foes = [x["player"]["civilization"] for t in g["teams"] if t is not team for x in t]
                    t = datetime.fromisoformat(g["started_at"].replace("Z", "+00:00")).astimezone(tz)
                    seen[g["game_id"]] = dict(
                        id=g["game_id"], t=t.strftime("%-I:%M %p"), end=(t + timedelta(seconds=g["duration"] or 0)).strftime("%-I:%M %p"), ts=t.isoformat(), map=g["map"], dur=g["duration"],
                        win=me[0]["result"] == "win", civ=me[0]["civilization"], foes=foes,
                        mates=[x["player"]["name"] for x in team if x["player"]["profile_id"] != pid],
                    )
    return sorted(seen.values(), key=lambda x: x["ts"])


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    full = OUT / f"data/{year}_wrapped.json"
    if not full.exists():  # a fresh clone: rebuild the public page from the data the last public build saved in the repo
        return from_repo(year)
    d = json.loads(full.read_text())
    d["guests"] = [p for p in d["people"] if p.get("guest")]  # a few games with the squad: a short page
    d["people"] = [p for p in d["people"] if not p.get("guest")]
    for g in d["guests"]:
        g["day"] = guest_games(year, g["id"])
    custom = load_copy(year)
    d["copy"] = {
        p["name"]: {
            "title": f"{p['name']} in {year}",
            "why": f"{p['games'][1]} wins in {p['games'][0]} games",
            "colors": ("azure", "vert", "or", "gules")[i % 4],
            **custom.get(p["name"], {}),
        }
        for i, p in enumerate(d["people"] + d["guests"])
    }
    d["clips"] = {p.stem[len(year) + 1 :]: f"clips/{p.name}" for p in (OUT / "clips").glob(f"{year}_*.mp4")}
    odd = OUT / f"data/{year}_odd.json"  # wrapped_odd.py
    d["odd"] = json.loads(odd.read_text()) if odd.exists() else None
    fun = OUT / f"data/{year}_fun.json"  # wrapped_fun.py
    d["fun"] = json.loads(fun.read_text()) if fun.exists() else None
    edition = year
    if "--plus" in sys.argv[2:]:
        from wrapped_plus import enrich

        enrich(d, year)
        edition += "-plus"
    if "--public" in sys.argv[2:]:
        edition += "-public"
        d["public"] = True
        shown = set()
        for p in d["people"]:
            c, ids = d["copy"][p["name"]], {str(g["id"]) for g in p["chat"]["games"]}
            c["scenes"] = [x for x in c.get("scenes", []) if str(x["g"]) in ids][:1]  # the only scene talk() shows
            shown |= {str(x["g"]) for x in c["scenes"]}
        for p in d["guests"]:
            d["copy"][p["name"]].pop("quotes", None)
            d["copy"][p["name"]].pop("scenes", None)
            for key in ("choke", "thrown", "quick", "upset", "longest", "chat"):
                p.pop(key, None)
            for key in ("busy",):
                p["replay"].pop(key, None)
            p["detail"] = {k: v for k, v in p["detail"].items() if k in ("games", "kills", "vlost", "bestKills")}
            if p["detail"].get("bestKills"):
                p["detail"]["bestKills"].pop("said", None)
        for p in d["people"]:
            d["copy"][p["name"]].pop("quotes", None)  # this and the rest here: chat that is on no slide
            for key in ("choke", "thrown"):
                p.pop(key, None)
            for g in (p["quick"].get("win"), p["replay"].get("busy")):
                if g:
                    g.pop("said", None)
            for g in p["chat"]["games"]:
                if str(g["id"]) not in shown:
                    g["said"] = []
    if d.get("public"):  # what the public page shows, so anyone with the repo can rebuild and edit it
        saved = ROOT / f"wrapped/data/{year}_public.json"
        saved.parent.mkdir(exist_ok=True)
        saved.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
    write(d, year, edition)


def from_repo(year):
    """Build the public page from wrapped/data/<year>_public.json, taking titles and words fresh from the copy file."""
    d = json.loads((ROOT / f"wrapped/data/{year}_public.json").read_text())
    custom = load_copy(year)
    for name, c in d["copy"].items():
        scenes = c.get("scenes")
        c.update({k: v for k, v in custom.get(name, {}).items() if k not in ("quotes", "scenes")})
        if scenes is not None:
            c["scenes"] = scenes
    write(d, year, f"{year}-public")


def write(d, year, edition):
    fonts = "".join(
        f"@font-face{{font-family:'{name}';font-weight:{w};src:url(data:font/woff2;base64,{base64.b64encode(f.read_bytes()).decode()}) format('woff2')}}"
        for name, w, f in (
            ("Schibsted Grotesk", "800", ROOT / "wrapped/fonts/SchibstedGrotesk.woff2"),
            ("Inter", "500 700", ROOT / "wrapped/fonts/Inter.woff2"),
        )
        if f.exists()
    )
    page = (
        (ROOT / "wrapped-template.html")
        .read_text()
        .replace("/*FONTS*/", fonts)
        .replace("/*DATA*/null", json.dumps(d).replace("</", "<\\/"))
    )
    if "matches" in d:
        page = page.replace("/*PLUS_STYLE*/", (ROOT / "wrapped-plus.css").read_text())
        page = page.replace("/*PLUS_SCRIPT*/", (ROOT / "wrapped-plus.js").read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{edition}.html").write_text(page)
    if d.get("public") and year == "2026":
        (ROOT / "wrapped.html").write_text(page)  # the copy the squad site serves
    print(OUT / f"{edition}.html")


if __name__ == "__main__":
    main()
