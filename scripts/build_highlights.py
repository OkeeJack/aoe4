"""Build a standalone local video index next to a library.json file."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit


def build(manifest):
    rows = json.loads(manifest.read_text())
    if not rows:
        raise ValueError("Add at least one video")
    for row in rows:
        for key in ("file", "poster", "gameplay", "mapCut", "gameplayPoster", "mapPoster"):
            if key not in ("file", "poster") and not row.get(key):
                continue
            path = row[key]
            if urlsplit(path).scheme or Path(path).is_absolute() or not (manifest.parent / path).is_file():
                raise ValueError(f"Expected a local media file: {path}")
        for key in ("player", "title", "game", "date", "seconds"):
            if key not in row:
                raise ValueError(f"Missing {key}")
        row.setdefault("medium", "Gameplay")
        row.setdefault("kind", "Moments")
        row.setdefault("tags", [])
        row.setdefault("lines", [])
    template = Path(__file__).with_name("highlight_library.html").read_text()
    data = json.dumps(rows).replace("<", r"\u003c")
    page = template.replace("/*PLAYS*/[]", data)
    if not (manifest.parent.parent / "index.html").exists():
        page = page.replace('<a href="../index.html">Match reviews</a>', "")
    output = manifest.with_name("index.html")
    output.write_text(page)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    print(build(parser.parse_args().manifest))
