"""Build the Wrapped page: wrapped_page.py [year]   writes ~/aoe4-wrapped/<year>.html

Add --plus after the year for an interactive <year>-plus.html using the local replay and game data.
Needs data/<year>_wrapped.json (wrapped_stats.py) and optionally data/<year>_copy.json (each person's title, quotes and colors).
A clip named clips/<year>_<player>_<slot>.mp4 shows up on its slide by itself. Slots: kills, kd, comeback, upset,
villagers, quick, long.
"""
import base64, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "aoe4-wrapped"


def main():
    year = sys.argv[1] if len(sys.argv) > 1 else "2026"
    d = json.loads((OUT / f"data/{year}_wrapped.json").read_text())
    copy_file = OUT / f"data/{year}_copy.json"
    custom = json.loads(copy_file.read_text()) if copy_file.exists() else {}
    d["copy"] = {
        p["name"]: {
            "title": f"{p['name']} in {year}",
            "why": f"{p['games'][1]} wins in {p['games'][0]} games",
            "colors": ("azure", "vert", "or", "gules")[i % 4],
            **custom.get(p["name"], {}),
        }
        for i, p in enumerate(d["people"])
    }
    d["clips"] = {p.stem[len(year) + 1 :]: f"clips/{p.name}" for p in (OUT / "clips").glob(f"{year}_*.mp4")}
    edition = year
    if "--plus" in sys.argv[2:]:
        from wrapped_plus import enrich

        enrich(d, year)
        edition += "-plus"
    fonts = "".join(
        f"@font-face{{font-family:'{name}';font-weight:{w};src:url(data:font/woff2;base64,{base64.b64encode(f.read_bytes()).decode()}) format('woff2')}}"
        for name, w, f in (
            ("Schibsted Grotesk", "800", OUT / "fonts/SchibstedGrotesk.woff2"),
            ("Inter", "500 700", OUT / "fonts/Inter.woff2"),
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
    (OUT / f"{edition}.html").write_text(page)
    print(OUT / f"{edition}.html")


if __name__ == "__main__":
    main()
