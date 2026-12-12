"""Generate camera paths from converted replay tracks. Outputs shot JSON on stdout.
python scripts/direct_replay.py viewer/data/GAME.js shots.json [shot-id ...]
Optional 'follow' filters entities, e.g. {"owner": 1, "cat": "cavalry"}.
"""
import json
import math
import sys
from bisect import bisect_right
from pathlib import Path


def position(unit, t):
    track = unit["track"]
    if not track or not any(a <= t and (b is None or t < b) for a, b in unit["spans"]):
        return None
    i = 4 * (bisect_right(unit["times"], t) - 1)
    if i >= 0:
        return complex(track[i+1], track[i+2])


def direct(shot, units):
    anchor = complex(shot["x"], shot["z"])
    group = [u for u in units if u["cat"] in ("cavalry", "infantry", "ranged", "siege")
             and all(u.get(k) == v for k, v in shot.get("follow", {}).items())]
    times = list(range(shot["t0"], shot["t1"] + 1))
    centers = []
    center = anchor
    for t in times:
        points = [p for u in group if (p := position(u, t)) is not None
                  and abs(p-anchor) < 68 and abs(p-center) < 48]
        if points:
            weights = [math.exp(-((abs(p-center)/32)**2)) for p in points]
            target = sum(p*w for p, w in zip(points, weights))/sum(weights)
            target = anchor + (target-anchor) * min(1, 24/max(.01, abs(target-anchor)))
            delta = target-center
            center += delta * min(1, 4/max(.01, abs(delta)))
        centers.append(center)
    # Symmetric smoothing anticipates movement without trailing the subject.
    path = []
    for i, t in enumerate(times):
        window = centers[max(0, i-4):i+5]
        p = sum(window)/len(window)
        path.append([t, round(p.real, 2), round(p.imag, 2)])
    return dict(shot, path=path)


if __name__ == "__main__":
    viewer, plan, *ids = sys.argv[1:]
    text = Path(viewer).read_text()
    units = json.JSONDecoder().raw_decode(text, text.index("] = {")+4)[0]["entities"]
    for unit in units:
        unit["times"] = unit["track"][::4]
    print(json.dumps([direct(s, units) for s in json.loads(Path(plan).read_text())
                      if not ids or s["id"] in ids]))
