"""Run with python -m unittest discover -s scripts -p test_camera.py."""
import unittest
from unittest.mock import patch

from direct_replay import direct
from film_replay import Film


class CameraTests(unittest.TestCase):
    shot = dict(x=0, z=0, t0=0, t1=20)

    def unit(self, x, owner=1):
        return dict(cat="cavalry", owner=owner, track=[0, x, 0, 100],
                    times=[0], spans=[[0, None]])

    def test_no_target_holds_anchor(self):
        path = direct(self.shot, [self.unit(100)])["path"]
        self.assertEqual(path, [[t, 0, 0] for t in range(21)])

    def test_owner_and_distance_limits(self):
        shot = dict(self.shot, follow=dict(owner=1))
        path = direct(shot, [self.unit(40), self.unit(-40, 2)])["path"]
        self.assertEqual(path[-1], [20, 24, 0])
        for a, b in zip(path, path[1:]):
            self.assertLessEqual(abs(a[1]-b[1]), 4.01)

    def test_dead_units_stop_moving_the_camera(self):
        unit = self.unit(30)
        unit["spans"] = [[0, 2]]
        self.assertEqual(direct(self.shot, [unit])["path"][-1], [20, 8, 0])

    def test_log_noise_does_not_extend_timeout(self):
        film = Film.__new__(Film)
        with patch.object(film, "text", side_effect=["a", "ab", "abc", "unexpected"]), \
                patch("film_replay.time.sleep"), patch("film_replay.time.time", side_effect=range(9)):
            with self.assertRaises(TimeoutError):
                film.wait("unexpected", 0, 4)


if __name__ == "__main__":
    unittest.main()
