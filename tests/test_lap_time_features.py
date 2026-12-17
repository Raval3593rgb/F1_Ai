import csv
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.lap_completeness import analyze_lap_completeness
from analysis.lap_splitter import split_laps
from analysis.lap_time_features import extract_lap_time_features


def sample(timer, sector, recorded=None):
    return {"lap_time_s": timer, "sector": sector,
            "time_s": timer if recorded is None else recorded}


def segment(rows, reason="timed_start", lap_id=1):
    return {"lap_id": lap_id, "start_reason": reason, "rows": rows}


def lap():
    return [sample(i / 10, 1 + i // 4) for i in range(12)]


def features(rows, start="timed_start", end="finish"):
    segments = [segment(rows, start)]
    if end:
        segments.append(segment([sample(0.02, 1)], end, 2))
    return extract_lap_time_features(segments)[0]


S1 = "sector1_boundary_interval_s"
S2 = "sector2_boundary_interval_s"


class LapTimeFeatureTests(unittest.TestCase):
    def test_both_boundaries_are_cumulative(self):
        rows = lap()[1:]
        result = features(rows)
        self.assertTrue(result["features_valid"])
        self.assertEqual(result[S1], (0.3, 0.4))
        self.assertEqual(result[S2], (0.7, 0.8))
        self.assertEqual(result["first_lap_time_s"], 0.1)
        self.assertEqual(result["last_lap_time_s"], 1.1)
        self.assertAlmostEqual(result["observed_duration_s"], 1)

    def test_finish_belongs_to_previous_segment(self):
        for end in ("timed_start", "distance_jump", "timer_reset", "suspect", None):
            with self.subTest(end=end):
                result = features(lap(), end=end)
                self.assertFalse(result["finish_confirmed"])
                self.assertFalse(result["features_valid"])

    def test_partial_start_keeps_second_boundary(self):
        result = features(lap()[4:], start="recording_start")
        self.assertTrue(result["finish_confirmed"])
        self.assertFalse(result["features_valid"])
        self.assertIsNone(result[S1])
        self.assertEqual(result[S2], (0.7, 0.8))

    def test_partial_end_and_restart_keep_first_boundary(self):
        for end in (None, "timer_reset", "distance_jump"):
            result = features(lap()[:7], end=end)
            self.assertFalse(result["features_valid"])
            self.assertEqual(result[S1], (0.3, 0.4))
            self.assertIsNone(result[S2])

    def test_packet_loss_widens_interval(self):
        rows = lap()
        del rows[3:5]
        result = features(rows)
        self.assertEqual(result[S1], (0.2, 0.5))
        self.assertTrue(result["features_valid"])

    def test_large_gap_rejects_only_affected_boundary(self):
        rows = lap()
        for row in rows[4:]:
            row["lap_time_s"] += 2
            row["time_s"] += 2
        result = features(rows)
        self.assertIsNone(result[S1])
        self.assertIn("s1_gap", result["reasons"])
        self.assertEqual(result[S2], (2.7, 2.8))
        self.assertFalse(result["features_valid"])

    def test_pause_at_boundary_uses_game_clock_and_warns(self):
        rows = lap()
        for row in rows[4:]:
            row["time_s"] += 60
        result = features(rows)
        self.assertEqual(result[S1], (0.3, 0.4))
        self.assertIn("s1_recording_gap_or_pause", result["reasons"])
        self.assertAlmostEqual(result["observed_duration_s"], 1.1)
        self.assertTrue(result["features_valid"])

    def test_duplicate_samples(self):
        rows = lap()
        rows.insert(3, rows[3].copy())
        self.assertEqual(features(rows)[S1], (0.3, 0.4))

    def test_frozen_timer_at_transition(self):
        rows = lap()
        rows[4]["lap_time_s"] = 0.3
        result = features(rows)
        self.assertIsNone(result[S1])
        self.assertIn("s1_ambiguous", result["reasons"])

    def test_ambiguous_sector_order(self):
        for order in ((1, 2, 1, 2, 3), (1, 3), (3, 1, 2)):
            result = features([sample(i / 10, s) for i, s in enumerate(order)])
            self.assertIn("sector_order", result["reasons"])
            self.assertIsNone(result[S1])
            self.assertIsNone(result[S2])

    def test_timer_reset(self):
        rows = lap()
        rows[6]["lap_time_s"] = 0
        result = features(rows)
        self.assertIn("timer_reset", result["reasons"])
        self.assertIsNone(result["observed_duration_s"])
        self.assertIsNone(result[S1])
        self.assertIsNone(result[S2])

    def test_clock_conflicts(self):
        for value, reason in ((-1, "s1_missing_clock"), (0.1, "recording_time_reversed")):
            rows = lap()
            rows[4]["time_s"] = value
            result = features(rows)
            self.assertIn(reason, result["reasons"])
            self.assertIsNone(result[S1])

    def test_nonfinite_missing_negative_values(self):
        for value in (None, "", "nan", "inf", "-inf", -1):
            rows = lap()
            rows[3]["lap_time_s"] = value
            rows[4]["sector"] = value
            rows[-1]["lap_time_s"] = value
            result = features(rows)
            self.assertEqual(result[S1], (0.2, 0.5))
            self.assertEqual(result["last_lap_time_s"], 1.0)
            self.assertFalse(result["features_valid"])

    def test_empty_legacy_and_single_sample(self):
        self.assertEqual(extract_lap_time_features([]), [])
        for rows in ([], [{"time_s": 42}], [sample(0, 3)]):
            result = features(rows, "recording_start", None)
            self.assertFalse(result["features_valid"])
            self.assertIsNone(result[S1])
            self.assertIsNone(result[S2])
        self.assertIsNone(features([{"time_s": 42}])["last_lap_time_s"])

    def test_optional_completeness_by_id(self):
        segments = [segment(lap()), segment([], "finish", 2)]
        for status in ("PARTIAL_START", "PARTIAL_END", "INTERRUPTED", "UNVERIFIED"):
            checks = [{"lap_id": 2, "completion_status": "COMPLETE"},
                      {"lap_id": 1, "completion_status": status}]
            self.assertFalse(extract_lap_time_features(segments, checks)[0]["features_valid"])
        self.assertFalse(extract_lap_time_features(segments, [])[0]["features_valid"])

    def test_csv_splitter_completeness_integration(self):
        rows = [sample(0, 3, 0)]
        rows += [sample((20 * i + 1) / 100, 1 + i // 40, i / 5 + 0.1) for i in range(100)]
        rows.append(sample(0.02, 1, 20.1))
        for row, d in zip(rows, [995, *range(0, 1000, 10), 1]):
            row["lap_distance_m"] = d
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.csv"
            with path.open("w", newline="", encoding="utf8") as file:
                writer = csv.DictWriter(file, fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
            segments = split_laps(path, 1000)
        checks = analyze_lap_completeness(segments, 1000)
        original = deepcopy((segments, checks))
        result = extract_lap_time_features(segments, checks)
        self.assertEqual((segments, checks), original)
        self.assertEqual([r["features_valid"] for r in result], [False, True, False])
        self.assertEqual(result[1]["lap_id"], 2)
        self.assertEqual(result[1]["last_lap_time_s"], 19.81)
        self.assertEqual(result[1][S2], (15.81, 16.01))

    def test_sector_reversal_with_missing_timer(self):
        for timer, recorded in (("", 0.55), (None, ""), (0.55, "")):
            with self.subTest(timer=timer, recorded=recorded):
                rows = lap()
                rows.insert(6, sample(timer, 1, recorded))
                result = features(rows)
                self.assertIn("sector_order", result["reasons"])
                self.assertFalse(result["features_valid"])
                self.assertIsNone(result[S1])
                self.assertIsNone(result[S2])

    def test_sector_skip_with_missing_timer(self):
        rows = lap()
        rows.insert(3, sample("nan", 3, 0.25))
        result = features(rows)
        self.assertIn("sector_order", result["reasons"])
        self.assertFalse(result["features_valid"])
        self.assertIsNone(result[S1])
        self.assertIsNone(result[S2])

    def test_normal_order_with_missing_timer_at_transition(self):
        rows = lap()
        rows[4]["lap_time_s"] = None
        result = features(rows)
        self.assertTrue(result["features_valid"])
        self.assertEqual(result[S1], (0.3, 0.5))
        self.assertEqual(result[S2], (0.7, 0.8))

    def test_missing_timer_within_sector(self):
        rows = lap()
        del rows[5]["lap_time_s"]
        result = features(rows)
        self.assertNotIn("sector_order", result["reasons"])
        self.assertEqual(result[S1], (0.3, 0.4))
        self.assertEqual(result[S2], (0.7, 0.8))
        self.assertTrue(result["features_valid"])

    def test_sector_without_any_timers(self):
        rows = lap()
        for row in rows[4:8]:
            row["lap_time_s"] = ""
        result = features(rows)
        self.assertNotIn("sector_order", result["reasons"])
        self.assertFalse(result["features_valid"])
        self.assertIsNone(result[S1])
        self.assertIsNone(result[S2])
        self.assertIn("s1_boundary_unavailable", result["reasons"])
        self.assertIn("s2_boundary_unavailable", result["reasons"])

    def test_missing_timer_does_not_mutate_inputs(self):
        rows = lap()
        rows.insert(6, sample(None, 1, 0.55))
        segments = [segment(rows), segment([], "finish", 2)]
        checks = [{"lap_id": 1, "completion_status": "COMPLETE"}]
        original = deepcopy((segments, checks))
        extract_lap_time_features(segments, checks)
        self.assertEqual((segments, checks), original)
