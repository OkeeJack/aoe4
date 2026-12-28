"""Nightly refresh: pull every ranked team game for the squad from AoE4World,
then write data/summary.json (per-player stats) and data/analysis.json
(leaks, tilt check, win-predictor model) for the web app.

Usage: python scripts/refresh.py [--fixture DIR] [--data-dir DIR]
  --fixture DIR   read saved API responses from DIR instead of the network (for testing)
  --data-dir DIR  write JSON here instead of data/ (for testing; the nightly run uses data/)

Stages, in order: fetch games, summarise each one into the cache, build metrics
and tracked targets, write the JSON the site reads.
"""
import json, os, sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from refreshlib.cheaters import build_cheaters
from refreshlib.fetch import fetch_games
from refreshlib.http import make_getter
from refreshlib.metrics import build_details, build_pre_summary
from refreshlib.output import write_outputs
from refreshlib.summaries import M_KEYS, coverage_report, refresh_summaries
from refreshlib.targets import FOCUS_KEYS
from refreshlib.trendstats import build_report, slim_for_page
from refreshlib.windows import build_windows


def _arg(argv, flag):
    if flag not in argv:
        return None
    i = argv.index(flag)
    if i + 1 >= len(argv):
        raise SystemExit(f"{flag} needs a value")
    return argv[i + 1]


def main(argv=None, now=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fixture = _arg(argv, "--fixture")
    data_dir = _arg(argv, "--data-dir") or os.path.join(root, "data")
    with open(os.path.join(root, "config.json")) as f:
        cfg = json.load(f)
    players = cfg["players"]
    names = [p["name"] for p in players]
    by_id = {p["id"]: p["name"] for p in players}
    tz = ZoneInfo(cfg.get("timezone", "America/Los_Angeles"))
    if now is None:
        now = datetime.now(timezone.utc)
    get = make_getter(fixture)
    profiles, games, per_player = fetch_games(get, players, by_id, tz, fixture)
    summary, analysis, by_sess = build_pre_summary(games, per_player, profiles, names, tz, now)
    cache_path = os.path.join(data_dir, "game_metrics.json")
    targets_path = os.path.join(data_dir, "targets.json")
    cache, _summary_report = refresh_summaries(get, games, now, fixture, cache_path, {str(i) for i in by_id})
    if os.path.exists(targets_path):
        with open(targets_path) as f:
            targets = json.load(f)
    else:
        targets = {}
    features = cfg.get("features") or {}
    # Off unless config.json features.trends is true. The gap is team MMR, the same control as trends.py.
    trend_page = None
    trend_focus = None
    if features.get("trends"):
        gap = {str(r["id"]): r["tm"] - r["om"] for r in games if r.get("tm") is not None and r.get("om") is not None}
        trend_page = slim_for_page(build_report(cache, M_KEYS, players, gap), FOCUS_KEYS)
        trend_focus = {name: set(keys) for name, keys in trend_page["focus"].items()}
    details = build_details(games, per_player, profiles, names, by_id, tz, now, cache, targets, data_dir, by_sess, analysis, trend_focus)
    if trend_page:
        details["trends"] = {"minSide": trend_page["minSide"], "players": trend_page["players"]}
    if features.get("windows"):
        details["windows"] = build_windows(games, cache, names, {name: pid for pid, name in by_id.items()}, now, tz)
    details["cheaters"] = build_cheaters(games, cache, by_id)
    summary["summaryCoverage"] = details["summaryCoverage"] = coverage_report(games, cache)
    details["coverage"] = [summary["summaryCoverage"]["withSummary"], summary["summaryCoverage"]["total"]]
    write_outputs(data_dir, cache_path, targets_path, cache, targets, summary, analysis, details)
    print(f"{len(games)} unique ranked team games; {len(by_sess)} sessions; model on {analysis['model']['n']} games")
    return summary, analysis, details


if __name__ == "__main__":
    main()
