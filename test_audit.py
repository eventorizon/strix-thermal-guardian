# SPDX-License-Identifier: GPL-2.0-or-later
import unittest

from audit import audit


class AuditTests(unittest.TestCase):
    def test_return_and_open_pause(self):
        rows = [(ms, 42000, gpu, 33000) for ms, gpu in
                [(0, 49000), (25, 41000), (75, 43000), (100, 49000)]]
        report = audit(rows, True)
        self.assertEqual(report["returns_within_55_ms"], 1)
        self.assertEqual(report["events"][1]["minimum_ms"], 145)
        self.assertEqual(report["events"][0]["resume_ms"], 75)
        self.assertTrue(report["still_paused"])

    def test_gap_and_trip(self):
        rows = [(0, 41000, 38000, 34000), (200, 42500, 38000, 34000)]
        report = audit(rows)
        self.assertEqual(report["longest_gap_ms"], 200)
        self.assertEqual(report["peaks"]["Tctl"]["ms"], 200)
        with self.assertRaises(ValueError):
            audit(rows + [(225, 42500, 55000, 34000)])
        with self.assertRaises(ValueError):
            audit([])
