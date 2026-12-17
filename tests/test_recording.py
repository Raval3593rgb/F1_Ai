import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import main
from analysis.session_analyzer import SessionAnalyzer
from telemetry.udp_receiver import UDPReceiver


class RecordingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        with patch("telemetry.data_logger.__file__", str(root / "src/telemetry/data_logger.py")), \
                patch.object(main, "UDPReceiver", return_value=UDPReceiver(port=0)):
            self.window = main.F1Assistant()
        w = self.window
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        self.folder = w.data_logger.data_dir
        self.assertEqual(self.folder, root / "data/sessions")
        w.session_info = dict(session_uid=42, track_name="Monza", track_id=11,
                              session_name="Time Trial", track_length=5798,
                              weather=0, track_temperature=35, air_temperature=22)
        w.participant_info = dict(session_uid=42, player_index=0, driver_name="Tester",
                                  team_name="Test", team_id=1, race_number=7)
        w.session_history_info = dict(session_uid=42, car_index=0, best_lap_number=1,
                                      laps=[dict(lap_number=1, lap_time_s=90,
                                                 sector1_time_s=30, sector2_time_s=30,
                                                 sector3_time_s=30, lap_valid=True)])

    def record(self):
        self.window.start_button.click()
        logger = self.window.data_logger
        logger.update_fuel(12.5)
        tyres = dict.fromkeys(("FL", "FR", "RL", "RR"), 85)
        logger.log(dict(speed=250, rpm=11000, gear=7, tyres_surface=tyres, tyres_inner=tyres))
        self.assertTrue(logger.recording)
        self.csv_file = logger.file

    def assert_saved(self):
        self.assertFalse(self.window.data_logger.recording)
        self.assertTrue(self.csv_file.closed)
        path, = self.folder.glob("*.csv")
        metadata = path.with_suffix(".metadata.json")
        self.assertEqual(set(self.folder.iterdir()), {path, metadata})
        with path.open(encoding="utf-8", newline="") as f:
            row, = csv.DictReader(f)
        self.assertEqual((row["speed_kmh"], row["fuel_kg"]), ("250", "12.5"))
        data = json.loads(metadata.read_text(encoding="utf-8"))
        self.assertEqual(data["session"]["uid"], 42)
        self.assertEqual(data["driver"]["name"], "Tester")
        self.assertEqual(data["lap_history"]["laps"], self.window.session_history_info["laps"])
        analyzer = SessionAnalyzer(path)
        self.assertEqual(analyzer.load(), 1)
        self.assertEqual(analyzer.metadata, data)
        page = self.window.pages.widget(2)
        page.analyzer = analyzer
        page.update_session_history()
        page.refresh_analysis()
        self.assertEqual(page.history_table.item(0, 1).text(), "1:30.000")
        for curves in (page.speed_curves, page.rpm_curves, page.fuel_curves, page.tyre_curves):
            for curve in curves.values():
                self.assertEqual(len(curve.getData()[0]), 1)

    def close_window(self):
        w = self.window
        self.assertTrue(w.close())
        self.assertFalse(w.connection_timer.isActive())
        self.assertFalse(w.graph_timer.isActive())
        self.assertFalse(w.udp_receiver.isRunning())
        self.assertFalse(w.udp_receiver.running)

    def test_stop_button(self):
        self.record()
        self.window.stop_button.click()
        self.assert_saved()
        self.assertTrue(self.window.start_button.isEnabled())
        self.assertFalse(self.window.stop_button.isEnabled())

    def test_close_recording(self):
        self.record()
        self.close_window()
        self.assert_saved()

    def test_close_idle(self):
        self.close_window()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_close_before_first_sample(self):
        self.window.start_button.click()
        self.close_window()
        self.assertFalse(self.window.data_logger.recording)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_repeated_stop_then_close(self):
        self.record()
        logger = self.window.data_logger
        with patch.object(logger, "stop", wraps=logger.stop) as stop, \
                patch.object(main, "save_session_metadata", wraps=main.save_session_metadata) as save:
            self.window.stop_recording()
            self.window.stop_recording()
            self.close_window()
            stop.assert_called_once_with()
            save.assert_called_once()
        self.assert_saved()

    def test_session_mismatch_preserves_csv_only(self):
        self.record()
        self.window.participant_info["session_uid"] = 43
        self.close_window()
        self.assertTrue(self.csv_file.closed)
        self.assertEqual(list(self.folder.iterdir()), [self.window.data_logger.current_filepath])

    def test_restart_after_empty_stop(self):
        self.window.start_button.click()
        self.window.stop_button.click()
        self.assertEqual(list(self.folder.iterdir()), [])
        self.record()
        self.close_window()
        self.assert_saved()

    def test_close_after_new_recording_does_not_reuse_previous_path(self):
        self.record()
        self.window.stop_button.click()
        original = {p: p.read_bytes() for p in self.folder.iterdir()}
        self.window.start_button.click()
        self.close_window()
        self.assertEqual({p: p.read_bytes() for p in self.folder.iterdir()}, original)
