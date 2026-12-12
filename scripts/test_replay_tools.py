import json
import tempfile
import unittest
from pathlib import Path

from build_highlights import build
from film_replay import validate


class ReplayToolsTests(unittest.TestCase):
    def test_camera_plan(self):
        shot = dict(id="play-1", t0=1, t1=5, path=[[1, 0, 0], [5, 1, 2]])
        validate([shot])
        for change in [dict(id="../bad"), dict(speed=0), dict(zoom=float("nan")),
                       dict(t1=1), dict(path=shot["path"][::-1]), dict(t0="2")]:
            with self.assertRaises(ValueError):
                validate([dict(shot, **change)])
        with self.assertRaises(ValueError):
            validate([shot, shot])

    def test_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "library.json"
            row = dict(file="test.mp4", poster="test.jpg", title="</script>Title",
                       game="Map", player="Test", date="2026", seconds=10)
            manifest.write_text(json.dumps([row]))
            with self.assertRaises(ValueError):
                build(manifest)
            for field in ("file", "poster"):
                (manifest.parent / row[field]).touch()
            html = build(manifest).read_text()
            self.assertNotIn("</script>Title", html)
            self.assertIn('"kind": "Moments"', html)
