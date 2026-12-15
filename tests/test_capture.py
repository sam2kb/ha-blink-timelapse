from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import helpers
from app.capture import _CAPTURE_NOTIFICATION_ID, capture_round, run_capture
from app.ha_api import HomeAssistantHttpError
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
            failures = capture_round(settings, ha, ZoneInfo("UTC"), stop)

            self.assertEqual(failures, {
                "camera.unavailable": "camera is unavailable",
                "camera.failed": "Blink trigger failed",
            })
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

    def test_distinguishes_missing_cameras_from_api_and_snapshot_failures(self) -> None:
        with TemporaryDirectory() as directory:
            settings = helpers.make_settings(Path(directory), capture_cameras=(
                "camera.unauthorized", "camera.missing", "camera.snapshot",
            ))
            ha = Mock()
            ha.get_entity_state.side_effect = [HomeAssistantHttpError(401, "unauthorized"), None, "idle"]
            ha.save_snapshot.return_value = False
            stop = Mock(spec=Event)
            stop.is_set.return_value = False
            stop.wait.return_value = False

            failures = capture_round(settings, ha, ZoneInfo("UTC"), stop)

        self.assertEqual(failures, {
            "camera.unauthorized": "Home Assistant state lookup failed (HTTP 401)",
            "camera.missing": "camera entity not found",
            "camera.snapshot": "Home Assistant snapshot failed",
        })
        ha.trigger_camera.assert_called_once_with("camera.snapshot")

    def test_capture_loop_recovers_and_retries_unsent_alert(self) -> None:
        settings = helpers.make_settings(Path("."), capture_cameras=("camera.entry",))
        ha = Mock(enabled=True)
        ha.timezone.return_value = "UTC"
        ha.create_notification.side_effect = [False, True]
        stop = Mock(spec=Event)
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, False, False, False, False, True]
        with (
            patch("app.capture.capture_round", side_effect=[
                RuntimeError("first"), RuntimeError("second"), RuntimeError("third"),
                RuntimeError("fourth"), {},
            ]) as capture,
            self.assertLogs("app.capture", level="WARNING") as logs,
        ):
            run_capture(settings, ha, stop)

        self.assertEqual(capture.call_count, 5)
        self.assertIn("retrying at the next interval", "\n".join(logs.output))
        self.assertEqual(ha.create_notification.call_count, 2)
        self.assertEqual(ha.create_notification.call_args.args[0], _CAPTURE_NOTIFICATION_ID)
        ha.dismiss_notification.assert_called_once_with(_CAPTURE_NOTIFICATION_ID)
