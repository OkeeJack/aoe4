"""Build a film-session page: film_page.py folder  (the folder holds session.json and the clips film_replay.py made)."""
import json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path.home() / "aoe4-replay-viewer/viewer/data"


def main():
    folder = Path(sys.argv[1]).resolve()
    s = json.loads((folder / "session.json").read_text())
    notes_file = ROOT / "scripts/film_notes" / (s["game"].split("_")[-1] + ".json")
    if notes_file.exists():
        notes = json.loads(notes_file.read_text())
        for m in s["moments"]:
            note = notes.get(Path(m["clip"]).name)
            if note:
                m["practice"] = note
    text = (DATA / f"{s['game']}.js").read_text()
    d = json.loads(text[text.index("] = ") + 4 :].rstrip().rstrip(";"))
    teams = {True: [], False: []}
    for p in d["players"]:
        teams[p["name"] in s["us"]].append(d["army"]["players"][str(p["idx"])]["armyValue"])
    s["army"] = {
        "step": d["army"]["step"],
        **{k: [sum(v) for v in zip(*teams[t])] for k, t in (("us", True), ("them", False))},
    }

    clips = [m["clip"] for m in s["moments"]] + [c for c, _ in s.get("compare", {}).get("clips", [])]
    clips.extend(m["tracking"] for m in s["moments"] if m.get("tracking"))
    for c in clips:
        mp4, jpg = folder / f"{c}.mp4", folder / f"{c}.jpg"
        if not mp4.exists():
            print(f"missing {mp4}")
        elif not jpg.exists():
            secs = float(
                subprocess.check_output(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp4]
                )
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-y",
                    "-ss",
                    str(secs / 2),
                    "-i",
                    mp4,
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1280:-1",
                    jpg,
                ],
                check=True,
            )
    page = (
        (ROOT / "film-template.html").read_text().replace("/*DATA*/null", json.dumps(s).replace("</", "<\\/"))
    )
    (folder / "index.html").write_text(page)
    print(folder / "index.html")


if __name__ == "__main__":
    main()
