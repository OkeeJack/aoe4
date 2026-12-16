"""Find actionable, MMR-controlled win trends for each squad player.

Usage: python scripts/trends.py            (reads data/*.json, prints a report; --json also writes data/trends.json)

Every finding is controlled for the team MMR gap where the gap is known (data/game_features.csv),
and reported with n, win rates either side of a data-chosen threshold, and an MMR-adjusted odds ratio.

The same estimates are shown on the Players tab when config.json features.trends is true.
"""
import json, math, os, sys

from refreshlib.trendstats import build_report, gap_from_csv, line

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cfg = json.load(open(os.path.join(ROOT, "config.json")))
    details = json.load(open(os.path.join(ROOT, "data", "details.json")))
    cache = json.load(open(os.path.join(ROOT, "data", "game_metrics.json")))
    report = build_report(cache, details["keys"], cfg["players"], gap_from_csv(os.path.join(ROOT, "data", "game_features.csv")))
    if "--json" in argv:
        out = {k: v for k, v in report.items() if k != "_rows"}
        json.dump(out, open(os.path.join(ROOT, "data", "trends.json"), "w"), indent=1, default=float)
    print(f"rows {report['n_rows']} games {report['n_games']} with MMR gap {report['n_gap']}")
    for n, p in report["players"].items():
        print(f"\n== {n}: {p['n']} games, {p['w']} wins, civs {p['civs']}")
        for e in sorted(p["all"], key=lambda e: -(e.get("or", 1) and math.log(e.get("lo", 1e-9)))):
            print(line(e))
        print(f" -- {p['main']} only")
        for e in sorted(p["mainciv"], key=lambda e: -math.log(e.get("lo", 1e-9))):
            print(line(e))
    print(f"\n== squad pairs: {report['squad']['n']}")
    for e in report["squad"]["feats"]:
        print(line(e))
    return report


if __name__ == "__main__":
    main()
