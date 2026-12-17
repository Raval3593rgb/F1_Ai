import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.lap_splitter import split_laps
from analysis.session_analyzer import SessionAnalyzer


class LapSplitterTests(unittest.TestCase):
    fields = ("time_s", "lap_distance_m", "lap_time_s", "sector",
              "lap_number", "speed_kmh", "rpm")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "session.csv"

    def check(self, rows, expected, length=5798, fields=None):
        with self.path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(fields or self.fields)
            writer.writerows(rows)
        segments = split_laps(self.path, length)
        with self.path.open(encoding="utf-8-sig", newline="") as file:
            original = list(csv.DictReader(file))
        self.assertEqual([r for s in segments for r in s["rows"]], original)
        self.assertEqual([s["lap_id"] for s in segments], list(range(1, len(segments) + 1)))
        self.assertEqual([(s["start_reason"], len(s["rows"])) for s in segments], expected)

    def test_finish_with_constant_lap_number(self):
        self.check([(109.028, 5796.94, 86.265, 3, 2, 307, 11000),
                    (109.085, 3.07, 0.033, 1, 2, 307, 11000)],
                   [("recording_start", 1), ("finish", 1)])

    def test_start_after_run_up(self):
        self.check([(21.389, 5796.01, 0, 3, 2), (21.44, 2.16, 0.033, 1, 2)],
                   [("recording_start", 1), ("timed_start", 1)])

    def test_restart_isolates_teleport_sample(self):
        self.check([(65.837, 2704.48, 43.292, 2), (65.888, 5798.16, 0, 3),
                    (65.934, 4383.96, 0, 3)],
                   [("recording_start", 1), ("timer_reset", 1), ("distance_jump", 1)])

    def test_unexpected_timer_reset(self):
        self.check([(10, 900, 12, 1), (10.05, 902, 0, 1)],
                   [("recording_start", 1), ("timer_reset", 1)])

    def test_jumps_in_both_directions(self):
        self.check([(1, 700, 10, 1), (1.05, 2500, 10.05, 2), (1.1, 800, 10.1, 1)],
                   [("recording_start", 1), ("distance_jump", 1), ("distance_jump", 1)])

    def test_uncertain_crossings(self):
        for end, start, timer, sector in [(5700, 80, 0, 1), (5796, 3, 86, 1),
                                          (5796, 3, 0.02, 2), (5796, 3, "", 1)]:
            with self.subTest(end=end, timer=timer, sector=sector):
                self.check([(0, end, 86, 3), (0.05, start, timer, sector)],
                           [("recording_start", 1), ("suspect", 1)])

    def test_pause(self):
        self.check([(64.188, 2685.67, 42.775, 2), (65.382, 2688.41, 42.825, 2)],
                   [("recording_start", 2)])

    def test_partial_with_packet_loss_and_small_rollback(self):
        self.check([(1, 400, 5, 1, 2), (1.3, 425, 5.3, 1, 2),
                    (1.35, 423, 5.29, 1, 3), (1.4, 428, 5.4, 1, 3)],
                   [("recording_start", 4)])

    def test_missing_distance_at_line(self):
        self.check([(1, 5795, 85, 3), (1.05, "nan", "", ""), (1.1, 4, 0.05, 1)],
                   [("recording_start", 2), ("finish", 1)])

    def test_unknown_length_and_legacy_distance_only(self):
        for length in (None, 5798):
            self.check([(5796,), (3,)], [("recording_start", 1), ("suspect", 1)],
                       length, ("lap_distance_m",))

    def test_full_session_without_lap_fields(self):
        self.check([(0, 200, 9500), (1, 210, 10000)], [("recording_start", 2)],
                   None, ("time_s", "speed_kmh", "rpm"))
        analyzer = SessionAnalyzer(self.path)
        self.assertEqual(analyzer.load(), 2)
        self.assertEqual(analyzer.laps, [])

    def test_empty_csv(self):
        self.check([], [])
