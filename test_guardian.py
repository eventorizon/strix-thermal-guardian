# SPDX-License-Identifier: GPL-2.0-or-later
import sys
import time
import unittest
from guardian import Policy, demo, replay, supervise


class Tests(unittest.TestCase):
    def test_trace(self):
        stats, rows = replay(demo())
        p = Policy()
        actions = [p.step(*r) for r in rows]
        self.assertEqual(stats["fresh"], 121)
        self.assertEqual(actions[10], "run")
        self.assertEqual(actions[54], "pause")
        self.assertEqual(actions[96], "resume")

    def test_separate_clocks(self):
        p = Policy()
        for i in range(10):
            self.assertEqual(p.step(i*100, 58000 if i%2 else 44000,
                                    45000 if i%2 else 52000, 30000), "run")

    def test_recovery(self):
        p = Policy()
        self.assertEqual(p.step(1, 59000, 42000, 30000), "pause")
        self.assertEqual(p.step(30, 53500, 49000, 30000), "hold")
        self.assertEqual(p.step(60, 54000, 48000, 30000), "hold")
        self.assertEqual(p.step(85, 54000, 48000, 30000), "resume")

    def test_early(self):
        p = Policy(early=True)
        for t, cpu, gpu, action in [
            (0, 41000, 46000, "run"), (25, 41000, 49000, "pause"),
            (50, 49000, 44000, "hold"), (75, 48000, 45000, "hold"),
            (100, 47000, 45000, "resume"), (150, 45000, 47000, "run"),
            (450, 45000, 47000, "run"), (650, 45000, 47000, "pause")]:
            self.assertEqual(p.step(t, cpu, gpu, 33000), action)
        with self.assertRaises(ValueError):
            p.step(675, 41000, 55000, 33000)

    def test_rebound(self):
        p = Policy(early=True)
        for n, (gpu, action) in enumerate([
            (49000, "pause"), (42000, "hold"), (49000, "hold"),
            (41000, "hold"), (41000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*5, (42000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*9, (42000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*9, (42000, "resume"), *[(42000, "run")]*6,
            (49000, "pause"), (41000, "hold"), (41000, "hold"), (42000, "resume")
        ]):
            self.assertEqual(p.step(n*25, 46000, gpu, 32000), action)

    def test_missing_and_warm_frames(self):
        p = Policy(early=True)
        for t, gpu, expected in [(0, 49000, "pause"), (25, 41000, "hold"),
                                 (125, 41000, "hold"), (150, 46000, "hold"),
                                 (175, 43000, "hold"), (180, 43000, "hold"),
                                 (200, 43000, "resume"), (205, 53000, "pause")]:
            self.assertEqual(p.step(t, 48000, gpu, 30000), expected)
        with self.assertRaises(ValueError):
            p.step(210, 47000, 47000, 50000)

    def test_thermal_trip_during_hold(self):
        p = Policy()
        p.step(0, 60000, 36000, 30000)
        p.step(25, 60000, 36000, 30000)
        with self.assertRaises(ValueError):
            p.step(50, 60000, 36000, 30000)
        with self.assertRaises(ValueError):
            Policy().step(float("nan"), 41000, 41000, 30000)

    def test_refusal(self):
        for r in [(500, 30000, 31000, 32000), (1, 30000, 55000, 30000),
                  (1, 0, 40000, 30000), (1, 35000, 45000, 50000)]:
            p = Policy()
            p.step(0, 30000, 31000, 32000)
            with self.assertRaises(ValueError):
                p.step(*r)
        with self.assertRaises(ValueError):
            replay(demo()[:-1])

    @unittest.skipUnless(sys.platform == "linux", "Linux signals")
    def test_child(self):
        def rows():
            for i in range(100):
                yield (i*25, 59000 if 6 <= i < 12 else 40000, 42000, 30000)
                time.sleep(.025)
        self.assertEqual(supervise(rows(), ["/bin/sleep", "0.5"], 3), 0)

    @unittest.skipUnless(sys.platform == "linux", "Linux signals")
    def test_reader_loss(self):
        rows = [(0, 30000, 31000, 32000), (25, 31000, 31000, 32000)]
        with self.assertRaisesRegex(RuntimeError, "reader ended"):
            supervise(rows, ["/bin/sleep", "3"], 4)


if __name__ == "__main__":
    unittest.main()
