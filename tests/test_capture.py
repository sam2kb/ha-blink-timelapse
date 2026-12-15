from datetime import date
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import helpers
from app.capture import capture_round
from app.media import scan_completed_frames


class CaptureTests(unittest.TestCase):
    def test_staggers_active_cameras_and_skips_failed_triggers(self) -> None:
        with TemporaryDirectory() as directory:
            settings = helpers.make_settings(Path(directory), capture_cameras=(
                "camera.unavailable", "camera.entry", "camera.failed", "camera.driveway",
            ))
            ha = Mock()
            ha.get_entity_state.side_effect = ["unavailable", "idle", "idle", "idle"]
            ha.trigger_camera.side_effect = [True, False, True]

            def save_snapshot(_camera, path):
                Path(path).write_bytes(bytes.fromhex("ffd8ffdaffd9"))
                return True

            ha.save_snapshot.side_effect = save_snapshot
            stop = Mock(spec=Event)
            stop.is_set.return_value = False
            stop.wait.return_value = False
            capture_round(settings, ha, ZoneInfo("UTC"), stop)

            self.assertEqual(
                [call.args[0] for call in ha.trigger_camera.call_args_list],
                ["camera.entry", "camera.failed", "camera.driveway"],
            )
            self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [5, 30, 30, 5])
            groups = scan_completed_frames(settings.frames_dir, date.max)
            self.assertEqual({camera for _, camera in groups}, {"entry", "driveway"})
            self.assertEqual(len(list(settings.frames_dir.glob("*/*.jpg"))), 2)
            self.assertEqual({path.name for path in settings.frames_dir.iterdir()}, {"entry", "driveway"})

    def test_leaves_no_frame_when_snapshot_is_invalid(self) -> None:
        with TemporaryDirectory() as directory:
            settings = helpers.make_settings(Path(directory), capture_cameras=("camera.entry",))
            ha = Mock()
            ha.get_entity_state.return_value = "idle"
            ha.trigger_camera.return_value = True

            def save_snapshot(_camera, path):
                Path(path).write_bytes(b"invalid")
                return True

            ha.save_snapshot.side_effect = save_snapshot
            stop = Mock(spec=Event)
            stop.is_set.return_value = False
            stop.wait.return_value = False
            capture_round(settings, ha, ZoneInfo("UTC"), stop)
            self.assertEqual(list(settings.frames_dir.rglob("*.jpg")), [])
