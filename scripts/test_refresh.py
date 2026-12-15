"""Fixture tests for the nightly refresh. No network.

    python -m unittest discover -s scripts -p test_refresh.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from refresh import main  # noqa: E402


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
