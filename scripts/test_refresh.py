"""Fixture tests for the nightly refresh. No network.

    python -m unittest discover -s scripts -p test_refresh.py
"""
import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from refresh import main  # noqa: E402
from refreshlib.statsutil import (  # noqa: E402
    FDR_Q, MIN_GAMES, benjamini_hochberg, intervals_differ, med, too_few_games, two_sided_p, wilson_interval)
from refreshlib.summaries import M_KEYS  # noqa: E402
from refreshlib.cheaters import build_cheaters  # noqa: E402
from refreshlib.targets import apply_targets, measure_target  # noqa: E402


class RefreshFixtureTests(unittest.TestCase):
    def test_fixture_run_is_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fx, data = tmp / "fx", tmp / "data"
            subprocess.check_call([sys.executable, str(ROOT / "scripts" / "make_fixture.py"), str(fx), "--games", "80", "--seed", "3"])
            now = datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)
            args = ["--fixture", str(fx), "--data-dir", str(data)]
            main(args, now=now)
            names = ("summary.json", "analysis.json", "details.json", "targets.json", "game_metrics.json", "game_features.csv")
            first = {n: (data / n).read_bytes() for n in names}
            main(args, now=now)
            second = {n: (data / n).read_bytes() for n in names}
            self.assertEqual(first, second)
            details = json.loads(first["details.json"])
            summary = json.loads(first["summary.json"])
            self.assertEqual(details["coverage"][1], summary["squad"]["uniqueGames"])
            self.assertLessEqual(details["coverage"][0], details["coverage"][1])
            self.assertEqual(summary["pulled_ts"], "2026-12-15T20:00:00Z")
            self.assertIn("chew", summary["players"])
            self.assertNotIn("trends", details)
            self.assertNotIn("windows", details)
            cov = summary["summaryCoverage"]
            self.assertEqual(cov["withSummary"] + sum(cov["reasons"].values()), cov["total"])
            self.assertEqual(details["summaryCoverage"], cov)
            self.assertEqual(details["coverage"], [cov["withSummary"], cov["total"]])
            self.assertTrue(cov["periods"])
            self.assertIn("cheaters", details)
            self.assertEqual(details["cheaters"]["checked"], cov["withSummary"])


class CheaterCheckTests(unittest.TestCase):
    """Normal players at a rating are never flagged; a resource hack or a huge villager lead is."""

    def _games(self, cheat=None):
        rng = random.Random(5)
        squad = {1: "chew", 2: "Rosemite", 3: "jMulla"}
        base = {"feudal": 290, "castle": 850, "imperial": None, "v5": 20, "v10": 33, "v15": 45, "v20": 57,
                "r10": 1100, "r15": 1500, "g10": 5800, "g15": 11800, "m10": 250, "m15": 550, "apm": 85, "kd": 1.0, "vlost": 7, "kills": 55}
        sd = {"feudal": 30, "castle": 90, "v5": 1, "v10": 3, "v15": 6, "v20": 9, "r10": 150, "r15": 250, "g10": 600,
              "g15": 1300, "m10": 80, "m15": 150, "apm": 25, "kd": 0.3, "vlost": 5, "kills": 30}
        games, cache = [], {}
        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(120):
            gid, t = 1000 + i, t0 + timedelta(days=i)
            p, side, opp = {}, [], []
            for j in range(6):
                pid = (1, 2, 3)[j] if j < 3 else 500 + i * 3 + j
                m = [None if base[k] is None else max(0.1, rng.gauss(base[k], sd[k])) for k in M_KEYS]
                if cheat and i == 7 and j == 3:
                    for k, v in cheat.items():
                        m[M_KEYS.index(k)] = v
                p[str(pid)] = {"m": m, "civ": "english", "team": 0 if j < 3 else 1, "res": "win" if j < 3 else "loss"}
                who = {"id": pid, "name": f"p{pid}", "civ": "english", "mmr": 1050 + rng.randint(-30, 30), "rating": None}
                (side if j < 3 else opp).append(who)
            cache[str(gid)] = {"v": 11, "p": p}
            games.append({"id": gid, "t": t, "local": t, "win": 1, "tm": 1050, "om": 1050, "map": "Dry Arabia", "size": 3,
                          "dur": 1500, "mem": {}, "pid": 1, "opp": opp, "side": side, "rd": {"chew": 8}})
        return games, cache, squad

    def test_normal_players_are_not_flagged(self):
        games, cache, squad = self._games()
        out = build_cheaters(games, cache, squad)
        self.assertEqual(out["checked"], 120)
        self.assertEqual(out["oppChecked"], 360)
        self.assertEqual(out["games"], [])
        self.assertEqual(out["clean"]["n"], 120)

    def test_resource_hack_is_flagged(self):
        games, cache, squad = self._games({"r10": 3000, "r15": 4200, "v10": 47})
        out = build_cheaters(games, cache, squad)
        self.assertEqual([g["id"] for g in out["games"]], [1007])
        sus = out["games"][0]["sus"]
        self.assertEqual([s["id"] for s in sus], [503 + 7 * 3])
        self.assertEqual(sus[0]["name"], f"p{503 + 7 * 3}")
        self.assertIn("r10", [e["k"] for e in sus[0]["stats"]])
        self.assertEqual(out["flagged"]["n"], 1)
        self.assertEqual(out["flagged"]["rd"], 8)

    def test_apm_alone_is_not_flagged(self):
        games, cache, squad = self._games({"apm": 400, "kd": 20})
        self.assertEqual(build_cheaters(games, cache, squad)["games"], [])


class TargetMeasureTests(unittest.TestCase):
    def test_progress_and_hit_share_one_window(self):
        short = measure_target([1800, 1900, 1850], 1750, 1)
        self.assertFalse(short["hit"])
        self.assertEqual((short["since"], short["n"], short["need"]), (3, 3, 10))
        self.assertEqual(short["med"], med([1800, 1900, 1850]))
        # Games before the latest 10 are not the measure, even when they pull the longer median down.
        early = [1000] * 12 + [1800] * 10
        long = measure_target(early, 1750, 1)
        self.assertTrue(long["hit"])
        self.assertEqual(long["med"], 1800)
        self.assertEqual(long["n"], 10)
        self.assertEqual(med(early), 1000)
        self.assertFalse(measure_target([1700] * 10, 1750, 1)["hit"])
        self.assertTrue(measure_target([250] * 10, 280, -1)["hit"])
        self.assertFalse(measure_target([300] * 9, 280, -1)["hit"])

    def test_focus_card_uses_games_since_the_target_was_set(self):
        """A since-set median can clear the target before 10 games, without counting as hit.
        The last-20 median (the old progress number) stays on `now` and can disagree."""
        from datetime import timedelta
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
        now = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
        idx = M_KEYS.index("r15")
        names, pid = ["chew"], "4054175"
        games, cache = [], {}
        for i in range(35):
            day = datetime(2026, 12, 1, 12, tzinfo=tz) + timedelta(days=0 if i < 29 else 11)
            # 29 games on Dec 1 at 1400/min, then 6 on Dec 12 at 1900/min. Target was set Dec 10.
            local = day if i < 29 else datetime(2026, 12, 12, 12, tzinfo=tz)
            gid = 1000 + i
            games.append({"id": gid, "t": local.astimezone(timezone.utc), "local": local, "dur": 1200,
                          "win": i % 2, "tm": 1200, "om": 1200, "map": "Dry Arabia", "mem": {"chew": "french"}})
            me = {"m": [None] * len(M_KEYS), "team": 0, "civ": "french"}
            opp = {"m": [None] * len(M_KEYS), "team": 1, "civ": "english"}
            me["m"][idx] = 1900 if i >= 29 else 1400
            opp["m"][idx] = 1500
            cache[str(gid)] = {"v": 11, "p": {pid: me, "9": opp}}
        targets = {"chew": [{"k": "r15", "dir": 1, "base": 1600.0, "target": 1750, "set": "2026-12-10",
                             "win": 1720, "loss": 1475, "opp": 1500}]}
        details = {}
        apply_targets(names, games, cache, targets, now, tz, {"chew": 4054175}, details)
        card = next(t for t in details["focus"]["chew"] if t["set"] == "2026-12-10")
        self.assertFalse(card.get("hit"))
        self.assertEqual(card["nSince"], 6)
        self.assertEqual((card["progN"], card["need"], card["progMed"]), (6, 10, 1900))
        self.assertGreater(card["progMed"], card["target"])
        self.assertEqual(card["now"], 1400)


class SummaryCoverageTests(unittest.TestCase):
    def test_errors_are_classified_and_parse_errors_are_not_swallowed(self):
        import io
        import urllib.error
        from contextlib import redirect_stderr
        from email.message import EmailMessage
        from refreshlib.summaries import classify_summary_error, refresh_summaries

        def http(code):
            return urllib.error.HTTPError("http://aoe4world.com", code, "no", EmailMessage(), io.BytesIO())

        self.assertEqual(classify_summary_error(http(404)), "not_available")
        self.assertEqual(classify_summary_error(http(410)), "not_available")
        self.assertEqual(classify_summary_error(http(429)), "rate_limited")
        self.assertEqual(classify_summary_error(http(500)), "http_error")
        self.assertEqual(classify_summary_error(TimeoutError("timed out")), "timeout")
        self.assertEqual(classify_summary_error(urllib.error.URLError(TimeoutError("timed out"))), "timeout")
        self.assertEqual(classify_summary_error(json.JSONDecodeError("Expecting value", "", 0)), "parse_error")
        self.assertEqual(classify_summary_error(FileNotFoundError("x"), fixture=True), "not_available")
        self.assertIsNone(classify_summary_error(FileNotFoundError("x"), fixture=False))
        self.assertIsNone(classify_summary_error(RuntimeError("bug")))

        now = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            game = {"id": 7, "t": now - timedelta(days=1), "dur": 1000, "pid": 1}
            err = io.StringIO()

            def bad_json(path, **kw):
                raise json.JSONDecodeError("Expecting value", "doc", 0)

            with redirect_stderr(err):
                cache, report = refresh_summaries(bad_json, [game], now, "fixture", str(data / "game_metrics.json"), {"1"})
            self.assertIn("PARSE ERROR game 7", err.getvalue())
            self.assertEqual(report["byReason"]["parse_error"], 1)
            self.assertEqual(cache["7"]["reason"], "parse_error")
            self.assertNotIn("p", cache["7"])

            def bad_shape(path, **kw):
                return {"players": [1], "duration": 1000, "winReason": "surrender"}

            err = io.StringIO()
            with redirect_stderr(err):
                with self.assertRaises(TypeError):
                    refresh_summaries(bad_shape, [game], now, "fixture", str(data / "other.json"), {"1"})
            self.assertIn("PARSE ERROR game 7", err.getvalue())
            self.assertIn("TypeError", err.getvalue())

    def test_older_misses_retry_in_a_capped_batch_with_backoff(self):
        import io
        import urllib.error
        from email.message import EmailMessage
        from refreshlib.summaries import OLD_RETRY_CAP, refresh_summaries

        now = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
        # i=0 is 50 days old; i=39 is 11 days old, so the newest of these is still past the 3-day window.
        games = [{"id": i, "t": now - timedelta(days=50 - i), "dur": 1000, "pid": 1} for i in range(40)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "game_metrics.json"
            path.write_text(json.dumps({str(g["id"]): {"missing": True, "v": 11} for g in games}))
            calls = []

            def missing(path, **kw):
                calls.append(path)
                raise urllib.error.HTTPError("http://aoe4world.com", 404, "no", EmailMessage(), io.BytesIO())

            cache, report = refresh_summaries(missing, games, now, "fixture", str(path), {"1"})
            self.assertEqual(len(calls), OLD_RETRY_CAP)
            self.assertEqual(report["oldRetries"], OLD_RETRY_CAP)
            self.assertEqual(report["byReason"]["not_available"], OLD_RETRY_CAP)
            retried = [g for g in games if cache[str(g["id"])].get("next")]
            self.assertEqual(len(retried), OLD_RETRY_CAP)
            # Newest first, and not again until the backoff date.
            self.assertEqual(sorted(int(g["id"]) for g in retried), list(range(40 - OLD_RETRY_CAP, 40)))
            first = list(calls)
            calls.clear()
            refresh_summaries(missing, games, now, "fixture", str(path), {"1"})
            self.assertEqual(len(calls), OLD_RETRY_CAP)
            self.assertTrue(set(first).isdisjoint(calls))

            def mixed(path, **kw):
                calls.append(path)
                if "/games/1/" in path:
                    raise urllib.error.HTTPError("http://aoe4world.com", 429, "slow", EmailMessage(), io.BytesIO())
                raise TimeoutError("timed out")

            young = [
                {"id": 1, "t": now - timedelta(days=1), "dur": 1000, "pid": 1},
                {"id": 2, "t": now - timedelta(days=1), "dur": 1000, "pid": 1},
            ]
            path.write_text("{}")
            calls.clear()
            _, report = refresh_summaries(mixed, young, now, "fixture", str(path), {"1"})
            self.assertEqual(report["byReason"]["rate_limited"], 1)
            self.assertEqual(report["byReason"]["timeout"], 1)
            self.assertEqual(report["byReason"]["not_available"], 0)
            # Still inside the 3-day window, so the next run tries them again.
            calls.clear()
            refresh_summaries(mixed, young, now, "fixture", str(path), {"1"})
            self.assertEqual(len(calls), 2)


class WinRateTests(unittest.TestCase):
    def test_wilson_interval_and_the_sample_cutoff(self):
        self.assertEqual(MIN_GAMES, 10)
        self.assertTrue(too_few_games(9))
        self.assertFalse(too_few_games(10))
        self.assertIsNone(wilson_interval(0, 0))
        # 3 wins in 3 games is not a precise 100%: the 95% Wilson lower bound sits near 44%.
        lo, hi = wilson_interval(3, 3)
        self.assertAlmostEqual(lo, 0.4385, places=3)
        self.assertEqual(hi, 1.0)
        # 12 of 18 is the same rate on both sides of a split, so the intervals match.
        self.assertEqual(wilson_interval(12, 18), wilson_interval(12, 18))
        mid = wilson_interval(12, 18)
        self.assertLess(mid[0], 12 / 18)
        self.assertGreater(mid[1], 12 / 18)
        self.assertEqual(wilson_interval(0, 5)[0], 0.0)


class FalseDiscoveryTests(unittest.TestCase):
    def test_benjamini_hochberg_keeps_the_step_up_set(self):
        self.assertEqual(FDR_Q, 0.05)
        self.assertAlmostEqual(two_sided_p(0), 1.0)
        self.assertAlmostEqual(two_sided_p(1.959963984540054), 0.05, places=4)
        self.assertEqual(two_sided_p(float("nan")), 1.0)
        self.assertEqual(benjamini_hochberg([]), [])
        self.assertEqual(benjamini_hochberg([0.04]), [True])
        self.assertEqual(benjamini_hochberg([0.06]), [False])
        # Step-up: the larger p-value clears q*2/2, so the smaller one is kept too.
        self.assertEqual(benjamini_hochberg([0.04, 0.04]), [True, True])
        self.assertEqual(benjamini_hochberg([0.04, 0.9]), [False, False])
        # One real signal among many nulls does not get a free pass.
        self.assertEqual(benjamini_hochberg([0.001] + [0.5] * 99), [False] + [False] * 99)
        flagged = benjamini_hochberg([0.001, 0.5])
        self.assertEqual(flagged, [True, False])

    def test_a_benchmark_needs_a_real_win_rate_gap(self):
        # 12 of 18 either way (the Dry Arabia Feudal split) is not a mark.
        self.assertFalse(intervals_differ(12, 18, 12, 18))
        # A clean split is.
        self.assertTrue(intervals_differ(10, 10, 0, 10))
        # No games on one side is not a comparison.
        self.assertFalse(intervals_differ(0, 0, 5, 5))
        # Close rates on small samples overlap.
        self.assertFalse(intervals_differ(6, 9, 5, 8))


class TrendStatTests(unittest.TestCase):
    def test_a_real_effect_is_clear_and_a_late_stat_is_flagged(self):
        from refreshlib.trendstats import OUTCOME, bad_side, effect_clear, evaluate, slim_effect
        rng = random.Random(1)
        rows = []
        for i in range(200):
            x = float(i)
            p = 1 / (1 + math.exp(-(x - 100) / 30))
            rows.append({"f": {"r10": x}, "win": 1 if rng.random() < p else 0, "gap": rng.uniform(-30, 30)})
        found = evaluate(rows, "r10", 1)
        self.assertIsNotNone(found)
        self.assertTrue(effect_clear(found))
        self.assertGreater(found["lo"], 1)
        late = slim_effect({"k": "vl15", "label": "Villagers lost by 15 min", "unit": "", "dir": -1, "n": 100,
                            "or": 2.7, "lo": 1.6, "hi": 4.5, "nG": 80, "sd": 2, "thr": 2, "now": 4,
                            "wA": 60, "wB": 30, "nA": 50, "nB": 50})
        self.assertIn("already going against you", late["outcome"])
        self.assertTrue(late["clear"])
        self.assertTrue(bad_side({"dir": -1, "now": 4, "thr": 2}))
        self.assertFalse(effect_clear({"lo": 0.8, "hi": 1.3}))
        self.assertIn("vl15", OUTCOME)
        self.assertIn("m15", OUTCOME)


class WindowTests(unittest.TestCase):
    def test_season_and_ninety_days_and_small_civs_drop_out(self):
        from zoneinfo import ZoneInfo
        from refreshlib.windows import build_windows
        tz = ZoneInfo("America/Los_Angeles")
        now = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
        games = []
        for i in range(12):
            local = datetime(2026, 12, 10, 12, tzinfo=tz)
            games.append({"id": i, "local": local, "t": local, "season": 9, "win": i % 2, "map": "Dry Arabia",
                          "mem": {"chew": "french"}, "oc": ["english"], "dur": 1200, "tm": 1000, "om": 1000})
        for i in range(12, 21):
            local = datetime(2026, 12, 10, 12, tzinfo=tz)
            games.append({"id": i, "local": local, "t": local, "season": 9, "win": 1, "map": "Dry Arabia",
                          "mem": {"chew": "ottomans"}, "oc": ["english"], "dur": 1200, "tm": 1000, "om": 1000})
        old = datetime(2025, 1, 1, 12, tzinfo=tz)
        games.append({"id": 99, "local": old, "t": old, "season": 3, "win": 0, "map": "Lipany",
                      "mem": {"chew": "french"}, "oc": ["rus"], "dur": 1000, "tm": 1000, "om": 1000})
        built = build_windows(games, {}, ["chew"], {"chew": 1}, now, tz)
        self.assertEqual([x["id"] for x in built["order"]], ["all", "season", "d90"])
        self.assertEqual(built["season"]["label"], "This season")
        self.assertEqual(list(built["all"]["players"]["chew"]["byCiv"]), ["french"])
        self.assertNotIn("ottomans", built["all"]["players"]["chew"]["byCiv"])
        self.assertEqual(built["d90"]["players"]["chew"]["total"][0], 21)
        self.assertNotIn("Lipany", built["d90"]["maps"])
