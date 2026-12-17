import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.lap_matcher import match_laps


def official(number=2, total=86.280, first=27.653, second=29.424, valid=True):
    return dict(lap_number=number, lap_time_s=total, sector1_time_s=first,
                sector2_time_s=second, sector3_time_s=round(total - first - second, 3),
                lap_valid=valid)


def inputs(count=1):
    segments, checks, features = [], [], []
    for i in range(count):
        key = i + 1
        segments.append(dict(lap_id=key, start_reason="timed_start",
                             rows=[{"lap_number": "2"}]))
        checks.append(dict(lap_id=key, completion_status="COMPLETE", end_reason="finish"))
        features.append(dict(lap_id=key, features_valid=True, finish_confirmed=True,
                             sector1_boundary_interval_s=(27.633, 27.669),
                             sector2_boundary_interval_s=(57.052, 57.127),
                             last_lap_time_s=86.265, observed_duration_s=86.249))
    metadata = dict(session={"uid": 17957177711056566124}, driver={"player_index": 0},
                    lap_history={"laps": [official(1, 85.772, 27.814, 28.649), official()]})
    return segments, checks, features, metadata


class LapMatcherTests(unittest.TestCase):
    def assert_statuses(self, args, expected):
        results = match_laps(*args)
        self.assertEqual([r["match_status"] for r in results], expected)
        for result in results:
            self.assertTrue(result["reasons"])
            if result["match_status"] != "MATCHED":
                for field in ("official_lap_number", "official_lap_time_s", "lap_valid",
                              "sector1_time_s", "sector2_time_s", "sector3_time_s"):
                    self.assertNotIn(field, result)
        return results

    def test_monza_with_earlier_history(self):
        args = inputs(3)
        args[1][0]["completion_status"] = "PARTIAL_START"
        args[1][2]["completion_status"] = "PARTIAL_END"
        results = self.assert_statuses(args, ["NOT_APPLICABLE", "MATCHED", "NOT_APPLICABLE"])
        match = results[1]
        self.assertEqual((match["lap_id"], match["official_lap_number"]), (2, 2))
        self.assertEqual(match["official_lap_time_s"], 86.28)
        self.assertEqual(match["time_delta_s"], 0.015)
        self.assertEqual(match["sector2_time_s"], 29.424)

    def test_csv_number_constant_and_analysis_reordered(self):
        args = inputs(2)
        args[3]["lap_history"]["laps"].append(official(7, 87.0))
        args[2][1]["last_lap_time_s"] = 86.99
        args[2].reverse()
        results = self.assert_statuses(args, ["MATCHED", "MATCHED"])
        self.assertEqual([r["official_lap_number"] for r in results], [2, 7])

    def test_no_complete_segments(self):
        for status in ("PARTIAL_BOTH", "PARTIAL_END", "PARTIAL_START", "UNVERIFIED"):
            args = inputs()
            args[1][0]["completion_status"] = status
            self.assert_statuses(args, ["NOT_APPLICABLE"])

    def test_restart_and_teleport(self):
        for reason in ("timer_reset", "distance_jump"):
            args = inputs()
            args[1][0].update(completion_status="INTERRUPTED", end_reason=reason)
            self.assert_statuses(args, ["NOT_APPLICABLE"])

    def test_incomplete_history(self):
        args = inputs()
        args[3]["lap_history"]["laps"][1]["sector3_time_s"] = None
        self.assert_statuses(args, ["UNMATCHED"])
        args[3]["lap_history"]["laps"].pop(0)
        self.assert_statuses(args, ["INSUFFICIENT_DATA"])

    def test_last_timer_not_duration_and_fixed_limit(self):
        args = inputs()
        args[2][0].update(last_lap_time_s=86.13, observed_duration_s=50)
        self.assert_statuses(args, ["MATCHED"])
        args[2][0].update(last_lap_time_s=86.129, observed_duration_s=86.28)
        result = self.assert_statuses(args, ["UNMATCHED"])[0]
        self.assertAlmostEqual(result["min_gaps_s"][2], 0.151)

    def test_both_sector_intervals_required(self):
        for field, bounds in (("sector1_boundary_interval_s", (27.5, 27.6)),
                              ("sector2_boundary_interval_s", (29.4, 29.5))):
            args = inputs()
            args[2][0][field] = bounds
            self.assert_statuses(args, ["UNMATCHED"])

    def test_nearly_equal_results(self):
        args = inputs()
        args[3]["lap_history"]["laps"].append(official(3, 86.281))
        self.assert_statuses(args, ["AMBIGUOUS"])

    def test_invalid_completed_lap(self):
        args = inputs()
        args[3]["lap_history"]["laps"][1]["lap_valid"] = False
        self.assertIs(self.assert_statuses(args, ["MATCHED"])[0]["lap_valid"], False)

    def test_missing_metadata_or_history(self):
        for metadata in (None, {}, {"lap_history": {}}, {"lap_history": {"laps": []}}):
            self.assert_statuses((*inputs()[:3], metadata), ["INSUFFICIENT_DATA"])

    def test_shared_candidate(self):
        self.assert_statuses(inputs(2), ["AMBIGUOUS", "AMBIGUOUS"])

    def test_reversed_chronology(self):
        args = inputs(2)
        args[3]["lap_history"]["laps"].append(official(3, 87))
        args[2][0]["last_lap_time_s"] = 86.99
        self.assert_statuses(args, ["AMBIGUOUS", "AMBIGUOUS"])

    def test_ambiguous_neighbor_blocks_single_candidate(self):
        args = inputs(2)
        args[3]["lap_history"]["laps"].append(official(3, 86.48))
        args[2][1]["last_lap_time_s"] = 86.35
        self.assert_statuses(args, ["AMBIGUOUS", "AMBIGUOUS"])

    def test_identity_conflicts(self):
        for key, value in (("session_uid", 17957177711056566125), ("car_index", 1)):
            args = inputs()
            args[3]["lap_history"][key] = value
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])
            args = inputs()
            args[0][0]["rows"][0][key] = str(value)
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])

    def test_consistent_ids_with_csv_strings(self):
        args = inputs()
        args[0][0]["rows"][0].update(session_uid=str(args[3]["session"]["uid"]), player_index="0")
        self.assert_statuses(args, ["MATCHED"])

    def test_missing_and_inconsistent_features(self):
        for key, value in (("features_valid", False), ("finish_confirmed", False),
                           ("last_lap_time_s", float("nan")), ("sector1_boundary_interval_s", None),
                           ("sector2_boundary_interval_s", (57, 56)),
                           ("sector1_boundary_interval_s", (25, 28))):
            args = inputs()
            args[2][0][key] = value
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])

    def test_duplicate_and_missing_analysis(self):
        for index in (1, 2):
            args = inputs()
            args[index].append(args[index][0].copy())
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])
            args[index].clear()
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])

    def test_malformed_official_data(self):
        for key, value in (("sector3_time_s", 10), ("lap_number", 1),
                           ("lap_time_s", float("inf")), ("lap_valid", "False")):
            args = inputs()
            args[3]["lap_history"]["laps"][1][key] = value
            self.assert_statuses(args, ["INSUFFICIENT_DATA"])

    def test_no_input_mutation(self):
        args = inputs()
        original = deepcopy(args)
        first = match_laps(*args)
        self.assertEqual(first, match_laps(*args))
        self.assertEqual(args, original)

    def test_csv_pipeline(self):
        from analysis.lap_splitter import split_laps
        from analysis.lap_completeness import analyze_lap_completeness
        from analysis.lap_time_features import extract_lap_time_features
        from unittest.mock import mock_open, patch

        rows = ["time_s,lap_distance_m,lap_time_s,sector,lap_number", "0,995,0,3,2"]
        rows += [f"{i/5+0.1},{10*i},{(20*i+1)/100},{1+i//40},2" for i in range(100)]
        rows.append("20.1,1,0.02,1,2")
        with patch("builtins.open", mock_open(read_data="\n".join(rows))):
            segments = split_laps("test.csv", 1000)
        checks = analyze_lap_completeness(segments, 1000)
        times = extract_lap_time_features(segments, checks)
        metadata = {"lap_history": {"laps": [official(9, 19.95, 8, 8)]}}
        results = self.assert_statuses((segments, checks, times, metadata),
                                       ["NOT_APPLICABLE", "MATCHED", "NOT_APPLICABLE"])
        self.assertEqual(results[1]["official_lap_number"], 9)

    def test_unknown_segment_or_conflicting_finish(self):
        args = inputs()
        args[1][0]["end_reason"] = "timer_reset"
        self.assert_statuses(args, ["INSUFFICIENT_DATA"])
        args = inputs()
        args[0].append(args[0][0].copy())
        self.assert_statuses(args, ["INSUFFICIENT_DATA"] * 2)
