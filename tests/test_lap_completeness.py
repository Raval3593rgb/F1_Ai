import csv
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.lap_completeness import analyze_lap_completeness
from analysis.lap_splitter import split_laps


def sample(distance, timer, sector, time=None):
    return dict(lap_distance_m=distance, lap_time_s=timer, sector=sector,
                time_s=timer if time is None else time)


def lap():
    return [sample(d, d / 50, 1 + d // 400) for d in range(0, 1000, 10)]


def segment(rows, start="timed_start", number=1):
    return dict(lap_id=number, rows=rows, start_reason=start)


def classify(rows, start="timed_start", end="finish", length=1000):
    segments = [segment(rows, start)]
    if end:
        segments.append(segment([sample(1, 0.02, 1)], end, 2))
    return analyze_lap_completeness(segments, length)[0]


def split_rows(rows):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sample.csv"
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        return split_laps(path, 1000)


class CompletenessTests(unittest.TestCase):
    def test_splitter_integration_and_finish_direction(self):
        rows = [sample(990, 0, 3, 0), sample(995, 0, 3, 0.1)]
        rows += [dict(r, time_s=r["time_s"] + 0.2) for r in lap()]
        rows[2]["lap_time_s"] = 0.01
        rows += [sample(1, 0.02, 1, 20.22), sample(6, 0.12, 1, 20.32)]
        segments = split_rows(rows)
        original = deepcopy(segments)
        result = analyze_lap_completeness(segments, 1000)
        self.assertEqual(segments, original)
        self.assertEqual([r["completion_status"] for r in result],
                         ["PARTIAL_START", "COMPLETE", "PARTIAL_END"])
        self.assertEqual(result[1]["end_reason"], result[2]["start_reason"])
        self.assertEqual(result[1]["end_reason"], "finish")
        self.assertAlmostEqual(result[1]["coverage"], 0.99)

    def test_partial_both(self):
        result = classify(lap()[20:70], "recording_start", None)
        self.assertEqual(result["completion_status"], "PARTIAL_BOTH")

    def test_partial_start_with_finish(self):
        result = classify(lap()[30:], "recording_start")
        self.assertEqual(result["completion_status"], "PARTIAL_START")

    def test_finish_can_start_next_invalid_lap(self):
        rows = [dict(r, lap_valid="False") for r in lap()]
        self.assertEqual(classify(rows, "finish")["completion_status"], "COMPLETE")

    def test_no_confirmation_from_proximity_or_timed_start(self):
        for start, end in [("recording_start", "finish"), ("timed_start", None),
                           ("timed_start", "timed_start"), ("suspect", "finish"),
                           ("finish", "suspect")]:
            with self.subTest(start=start, end=end):
                self.assertEqual(classify(lap(), start, end)["completion_status"], "UNVERIFIED")

    def test_restart_and_distance_jump_end_previous_attempt(self):
        for reason in ("timer_reset", "distance_jump"):
            result = classify(lap()[:60], end=reason)
            self.assertEqual(result["completion_status"], "INTERRUPTED")
            self.assertEqual(result["end_reason"], reason)

    def test_teleport_does_not_add_distance(self):
        result = classify([sample(0, 0, 1), sample(500, 0.1, 2), sample(999, 0.2, 3)])
        self.assertEqual(result["completion_status"], "INTERRUPTED")
        self.assertEqual(result["coverage"], 0)
        self.assertIn("distance_jump", result["reasons"])

    def test_timer_reset_inside_segment(self):
        rows = lap()
        rows[50]["lap_time_s"] = 0
        result = classify(rows)
        self.assertEqual(result["completion_status"], "INTERRUPTED")
        self.assertIn("timer_reset", result["reasons"])

    def test_pause_packet_loss_and_jitter(self):
        rows = lap()
        del rows[30:32]
        for row in rows[50:]:
            row["time_s"] += 2
        rows[15]["lap_distance_m"] = 139
        rows[16]["lap_distance_m"] = 158
        result = classify(rows)
        self.assertEqual(result["completion_status"], "COMPLETE")
        self.assertAlmostEqual(result["coverage"], 0.99)

    def test_large_gap_not_filled(self):
        rows = lap()
        del rows[44:55]
        result = classify(rows)
        self.assertEqual(result["completion_status"], "UNVERIFIED")
        self.assertAlmostEqual(result["coverage"], 0.87)

    def test_missing_or_out_of_order_sectors(self):
        for sectors in ([], [1, 3], [1, 2, 1, 3]):
            rows = lap()
            for i, row in enumerate(rows):
                row["sector"] = sectors[i * len(sectors) // len(rows)] if sectors else ""
            self.assertEqual(classify(rows)["completion_status"], "UNVERIFIED")

    def test_missing_track_length(self):
        for length in (None, "", -1, 0, "nan", "inf"):
            result = classify(lap(), length=length)
            self.assertEqual(result["completion_status"], "UNVERIFIED")
            self.assertIsNone(result["coverage"])

    def test_empty_and_legacy(self):
        self.assertEqual(analyze_lap_completeness([]), [])
        for rows in ([], [dict(time_s="0", speed_kmh="230", rpm="9000")], lap()[:1]):
            self.assertEqual(classify(rows)["completion_status"], "UNVERIFIED")

    def test_negative_distance_and_invalid_values(self):
        rows = lap()
        rows[0]["lap_distance_m"] = -2
        for i, value in enumerate(("", "NaN", "inf", "-inf"), 10):
            rows[i]["lap_distance_m"] = value
        result = classify(rows)
        self.assertEqual(result["completion_status"], "COMPLETE")
        self.assertAlmostEqual(result["coverage"], 0.99)
        rows[20]["lap_time_s"] = -1
        self.assertEqual(classify(rows)["completion_status"], "UNVERIFIED")

    def test_low_coverage(self):
        result = classify(lap()[:-3])
        self.assertEqual(result["completion_status"], "UNVERIFIED")
        self.assertIn("low_coverage", result["reasons"])

    def test_zero_timer_on_both_sides_is_suspect(self):
        rows = [sample(995, 0, 3, 0.1), sample(1, 0, 1, 0.2)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "zero.csv"
            with path.open("w", newline="", encoding="utf8") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            segments = split_laps(path, 1000)
        self.assertEqual(segments[1]["start_reason"], "suspect")
        result = analyze_lap_completeness(segments, 1000)
        self.assertEqual([r["completion_status"] for r in result], ["UNVERIFIED"] * 2)

    def test_almost_frozen_timer(self):
        rows = lap()
        for row in rows:
            row["lap_time_s"] *= 0.01
        self.assertEqual(classify(rows)["completion_status"], "UNVERIFIED")

    def test_missing_endpoint(self):
        rows = lap()
        rows[-1]["lap_time_s"] = "nan"
        self.assertEqual(classify(rows)["completion_status"], "UNVERIFIED")

    def test_frozen_timer_during_motion(self):
        for start in (20, 0):
            with self.subTest(start=start):
                rows = lap()
                for i, row in enumerate(rows):
                    row["lap_time_s"] = (i - min(30, max(0, i - start))) / 5
                result = classify(rows)
                self.assertEqual(result["completion_status"], "UNVERIFIED")
                self.assertIn("frozen_timer_motion", result["reasons"])

    def test_short_repeated_timer_samples(self):
        rows = lap()
        rows.insert(21, sample(205, 4, 1, 4.05))
        rows.insert(22, sample(209, 4, 1, 4.1))
        self.assertEqual(classify(rows)["completion_status"], "COMPLETE")

    def test_accumulated_clock_drift(self):
        rows = lap()
        for row in rows:
            row["lap_time_s"] *= 2
        result = classify(rows)
        self.assertEqual(result["completion_status"], "UNVERIFIED")
        self.assertIn("clock_drift", result["reasons"])

    def test_clock_drift_followed_by_pause(self):
        rows = lap()
        for i, row in enumerate(rows):
            row["lap_time_s"] += min(10, max(0, i - 30)) / 10
            if i >= 50:
                row["time_s"] += 1
        self.assertAlmostEqual(rows[-1]["lap_time_s"], rows[-1]["time_s"])
        result = classify(rows)
        self.assertEqual(result["completion_status"], "UNVERIFIED")
        self.assertIn("clock_drift", result["reasons"])

    def test_long_pause_without_motion(self):
        rows = lap()
        for row in rows[21:]:
            row["time_s"] += 60
        rows.insert(21, sample(200, 4, 1, 64))
        result = classify(rows)
        self.assertEqual(result["completion_status"], "COMPLETE")
        self.assertAlmostEqual(result["coverage"], 0.99)

    def test_overlapping_coverage_intervals(self):
        rows = [sample(d, i / 10, 1) for i, d in enumerate((0, 10, 5, 8, 4, 15, 10, 15))]
        result = classify(rows, end=None)
        self.assertAlmostEqual(result["coverage"], 0.015)

    def test_interrupted_priority_with_missing_data(self):
        for reason in ("timer_reset", "distance_jump"):
            with self.subTest(reason=reason):
                result = classify([{}], end=reason, length=None)
                self.assertEqual(result["completion_status"], "INTERRUPTED")
                self.assertIn("too_few_samples", result["reasons"])
