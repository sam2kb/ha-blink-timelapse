from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import helpers
from app.media import probe_video
from app.worker import MOUNT_NOTIFICATION_ID


@unittest.skipUnless(
    helpers.FFMPEG and helpers.FFPROBE,
    "ffmpeg and ffprobe are required",
)
class WorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name)
        self.settings = helpers.make_settings(self.tmp)
        self.settings.mount_root.mkdir(parents=True)
        self.ha = helpers.FakeHomeAssistant()
        self.worker = helpers.make_worker(self.settings, self.ha)

    def _dest(self, frame_date: date, camera: str) -> Path:
        return self.settings.dest_root / camera / f"{frame_date.isoformat()}.mp4"

    def _local(self, frame_date: date, camera: str) -> Path:
        return self.settings.out_dir / f"{frame_date.isoformat()}_{camera}.mp4"

    def test_publish_and_idempotence(self) -> None:
        frames = helpers.make_frames(
            self.settings,
            helpers.YESTERDAY,
            "blink_front",
            4,
        )
        self.worker.run_once(now=helpers.NOW)

        destination = self._dest(helpers.YESTERDAY, "blink_front")
        self.assertTrue(destination.is_file())
        self.assertFalse(self._local(helpers.YESTERDAY, "blink_front").exists())
        self.assertIsNotNone(probe_video(helpers.FFPROBE, destination))
        self.assertTrue(all(frame.exists() for frame in frames))
        self.assertEqual(list(self.settings.out_dir.iterdir()), [])
        self.assertEqual(self.ha.notifications, [])

        state = helpers.load_state(self.settings)
        entry = state["pairs"]["2026-12-14|blink_front"]
        self.assertEqual(entry["status"], "published")
        self.assertEqual(entry["frame_count"], 4)

        self.worker.run_once(now=helpers.NOW)
        self.assertEqual(self.ha.notifications, [])
        self.assertTrue(destination.is_file())

    def test_backfill_partial_day_and_inactive_camera(self) -> None:
        older = date(2026, 12, 13)
        helpers.make_frames(self.settings, older, "blink_front", 4)
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_back", 1)
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_side", 1)
        self.ha.states["camera.blink_back"] = "idle"

        self.worker.run_once(now=helpers.NOW)
        self.assertTrue(self._dest(older, "blink_front").is_file())
        self.assertFalse(self._dest(helpers.YESTERDAY, "blink_back").exists())
        self.assertFalse(self._dest(helpers.YESTERDAY, "blink_side").exists())
        self.assertEqual(len(self.ha.notifications), 1)
        notification = self.ha.notifications[0]
        self.assertIn("blink_back", notification["id"])
        self.assertNotIn("blink_side", notification["id"])
        self.assertEqual(
            helpers.load_state(self.settings)["pairs"]["2026-12-14|blink_back"]["status"],
            "skipped",
        )

        self.worker.run_once(now=helpers.NOW)
        self.assertEqual(len(self.ha.notifications), 1)

    def test_current_day_is_not_processed(self) -> None:
        helpers.make_frames(self.settings, helpers.TODAY, "blink_front", 4)
        self.worker.run_once(now=helpers.NOW)
        self.assertFalse(self._dest(helpers.TODAY, "blink_front").exists())
        self.assertFalse(self._local(helpers.TODAY, "blink_front").exists())
        self.assertEqual(list(self.settings.out_dir.iterdir()), [])
        self.assertEqual(self.ha.notifications, [])

    def test_partial_day_alert_retries_after_camera_and_api_recover(self) -> None:
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_back", 1)
        self.ha.states["camera.blink_back"] = "unavailable"
        self.worker.run_once(now=helpers.NOW)
        self.assertEqual(self.ha.notifications, [])

        self.ha.states["camera.blink_back"] = "idle"
        with patch.object(self.ha, "create_notification", return_value=False) as notify:
            self.worker.run_once(now=helpers.NOW)
        notify.assert_called_once()
        self.worker.run_once(now=helpers.NOW)
        self.worker.run_once(now=helpers.NOW)
        self.assertEqual(len(self.ha.notifications), 1)
        self.assertIn("blink_back", self.ha.notifications[0]["id"])

    def test_zero_byte_frames_are_ignored(self) -> None:
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_front", 3)
        helpers.add_zero_byte_frame(
            self.settings,
            helpers.YESTERDAY,
            "blink_front",
            9999999999,
        )
        self.worker.run_once(now=helpers.NOW)
        destination = self._dest(helpers.YESTERDAY, "blink_front")
        self.assertTrue(destination.is_file())
        state = helpers.load_state(self.settings)
        self.assertEqual(
            state["pairs"]["2026-12-14|blink_front"]["frame_count"],
            3,
        )

    def test_corrupt_frame_fails_cleanly(self) -> None:
        frames = helpers.make_frames(
            self.settings,
            helpers.YESTERDAY,
            "blink_front",
            3,
        )
        corrupt = helpers.add_corrupt_frame(
            self.settings,
            helpers.YESTERDAY,
            "blink_front",
            9999999999,
        )
        self.worker.run_once(now=helpers.NOW)

        self.assertFalse(self._dest(helpers.YESTERDAY, "blink_front").exists())
        self.assertFalse(self._local(helpers.YESTERDAY, "blink_front").exists())
        self.assertEqual(list(self.settings.out_dir.iterdir()), [])
        self.assertTrue(all(frame.exists() for frame in frames))
        self.assertTrue(corrupt.exists())
        self.assertEqual(len(self.ha.notifications), 1)
        self.assertEqual(
            helpers.load_state(self.settings)["pairs"]["2026-12-14|blink_front"]["status"],
            "error",
        )

        self.worker.run_once(now=helpers.NOW)
        self.assertEqual(len(self.ha.notifications), 1)

    def test_mount_outage_encodes_locally_and_recovers(self) -> None:
        settings = helpers.make_settings(
            self.tmp,
            require_live_mount=True,
        )
        settings.mount_root.mkdir(parents=True, exist_ok=True)
        helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        ha = helpers.FakeHomeAssistant()
        worker = helpers.make_worker(settings, ha)

        worker.run_once(now=helpers.NOW)
        self.assertEqual(len(ha.notifications), 1)
        self.assertEqual(ha.notifications[0]["id"], MOUNT_NOTIFICATION_ID)
        self.assertTrue(self._local(helpers.YESTERDAY, "blink_front").is_file())
        self.assertFalse(self._dest(helpers.YESTERDAY, "blink_front").exists())
        state = helpers.load_state(settings)
        self.assertEqual(
            state["pairs"]["2026-12-14|blink_front"]["status"],
            "encoded",
        )
        self.assertTrue(state["mount_notified"])

        worker.run_once(now=helpers.NOW)
        self.assertEqual(len(ha.notifications), 1)

        live_settings = helpers.make_settings(
            self.tmp,
            require_live_mount=False,
        )
        live_worker = helpers.make_worker(live_settings, ha)
        live_worker.run_once(now=helpers.NOW)
        self.assertTrue(self._dest(helpers.YESTERDAY, "blink_front").is_file())
        self.assertFalse(self._local(helpers.YESTERDAY, "blink_front").exists())
        self.assertIn(MOUNT_NOTIFICATION_ID, ha.dismissed)
        state = helpers.load_state(settings)
        self.assertFalse(state["mount_notified"])
        self.assertEqual(
            state["pairs"]["2026-12-14|blink_front"]["status"],
            "published",
        )

    def test_publish_failure_keeps_local_and_recovers(self) -> None:
        fields = helpers.make_frames(
            self.settings,
            helpers.YESTERDAY,
            "blink_front",
            3,
        )
        self.settings.dest_root.mkdir(parents=True, exist_ok=True)
        obstruction = self.settings.dest_root / "blink_front"
        obstruction.write_text("blocks the camera directory", encoding="utf-8")

        self.worker.run_once(now=helpers.NOW)
        self.assertTrue(self._local(helpers.YESTERDAY, "blink_front").is_file())
        self.assertTrue(all(frame.exists() for frame in fields))
        self.assertEqual(len(self.ha.notifications), 1)
        self.assertEqual(
            helpers.load_state(self.settings)["pairs"]["2026-12-14|blink_front"]["status"],
            "error",
        )

        obstruction.unlink()
        self.worker.run_once(now=helpers.NOW)
        self.assertTrue(self._dest(helpers.YESTERDAY, "blink_front").is_file())
        self.assertFalse(self._local(helpers.YESTERDAY, "blink_front").exists())
        self.assertEqual(len(self.ha.notifications), 1)
        self.assertIn(
            "blink_timelapse_2026-12-14_blink_front",
            self.ha.dismissed,
        )
        self.assertEqual(
            helpers.load_state(self.settings)["pairs"]["2026-12-14|blink_front"]["status"],
            "published",
        )

    def test_existing_destination_is_used_without_encoding(self) -> None:
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_front", 3)
        self.worker.run_once(now=helpers.NOW)
        destination = self._dest(helpers.YESTERDAY, "blink_front")
        self.assertTrue(destination.is_file())

        self.settings.state_path.unlink()
        fresh_worker = helpers.make_worker(self.settings, self.ha)
        with patch("app.worker.encode_video") as encode_mock:
            fresh_worker.run_once(now=helpers.NOW)
        encode_mock.assert_not_called()
        self.assertTrue(destination.is_file())
        self.assertEqual(
            helpers.load_state(self.settings)["pairs"]["2026-12-14|blink_front"]["status"],
            "published",
        )

    def test_local_mode_keeps_video_and_needs_no_mount(self) -> None:
        settings = helpers.make_settings(self.tmp, output_mode="local")
        old_date = helpers.TODAY - timedelta(days=10)
        frames = helpers.make_frames(settings, old_date, "blink_front", 3)
        worker = helpers.make_worker(settings, self.ha)

        with patch("app.worker.mount_is_live") as mount_check:
            worker.run_once(now=helpers.NOW)
            worker.run_once(now=helpers.NOW)
        mount_check.assert_not_called()
        self.assertIsNotNone(probe_video(helpers.FFPROBE, self._local(old_date, "blink_front")))
        self.assertFalse(self._dest(old_date, "blink_front").exists())
        self.assertTrue(all(frame.exists() for frame in frames))
        self.assertEqual(self.ha.notifications, [])

    def test_recovers_missing_published_video_from_frames(self) -> None:
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_front", 3)
        destination = self._dest(helpers.YESTERDAY, "blink_front")
        self.worker.run_once(now=helpers.NOW)
        destination.unlink()

        self.worker.run_once(now=helpers.NOW)
        self.assertIsNotNone(probe_video(helpers.FFPROBE, destination))

    def test_local_video_is_not_probed_again_until_it_changes(self) -> None:
        settings = helpers.make_settings(self.tmp, output_mode="local")
        helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        helpers.make_worker(settings, self.ha).run_once(now=helpers.NOW)
        video = self._local(helpers.YESTERDAY, "blink_front")
        original = video.read_bytes()

        worker = helpers.make_worker(settings, self.ha)
        with patch("app.worker.probe_video", wraps=probe_video) as probe:
            worker.run_once(now=helpers.NOW)
            probe.assert_not_called()
            video.write_bytes(original[:len(original) // 2])
            worker.run_once(now=helpers.NOW)
            probe.assert_called_once()
        self.assertIsNotNone(probe_video(helpers.FFPROBE, video, expected_frames=3))

    def test_recovers_truncated_published_video_from_retained_frames(self) -> None:
        helpers.make_frames(self.settings, helpers.YESTERDAY, "blink_front", 3)
        self.worker.run_once(now=helpers.NOW)
        destination = self._dest(helpers.YESTERDAY, "blink_front")
        original = destination.read_bytes()
        with patch("app.worker.probe_video", wraps=probe_video) as probe:
            self.worker.run_once(now=helpers.NOW)
            probe.assert_not_called()
        destination.write_bytes(original[:len(original) // 2])

        self.worker.run_once(now=helpers.NOW)

        self.assertIsNotNone(probe_video(helpers.FFPROBE, destination, expected_frames=3))

    def test_different_video_preserves_both_copies_and_frames(self) -> None:
        old_date = helpers.TODAY - timedelta(days=10)
        local_settings = helpers.make_settings(self.tmp, output_mode="local")
        original = helpers.make_frames(local_settings, old_date, "blink_front", 3)
        helpers.make_worker(local_settings, self.ha).run_once(now=helpers.NOW)
        destination = self._dest(old_date, "blink_front")
        destination.parent.mkdir(parents=True)
        local_path = self._local(old_date, "blink_front")
        local_path.replace(destination)
        original_video = destination.read_bytes()
        for frame in original:
            frame.unlink()

        settings = helpers.make_settings(self.tmp, fps=12, delete_frames_after_video=True)
        frames = helpers.make_frames(settings, old_date, "blink_front", 4)
        helpers.make_worker(helpers.make_settings(
            self.tmp, fps=12, output_mode="local",
        ), self.ha).run_once(now=helpers.NOW)
        worker = helpers.make_worker(settings, self.ha)
        worker.run_once(now=helpers.NOW)
        worker.run_once(now=helpers.NOW)

        self.assertEqual(destination.read_bytes(), original_video)
        self.assertIsNotNone(probe_video(helpers.FFPROBE, local_path))
        self.assertTrue(all(frame.exists() for frame in frames))
        self.assertEqual(len(self.ha.notifications), 1)

    def test_removes_only_verified_local_video_inputs(self) -> None:
        settings = helpers.make_settings(
            self.tmp, output_mode="local", delete_frames_after_video=True,
        )
        frames = helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        worker = helpers.make_worker(settings, self.ha)
        worker.run_once(now=helpers.NOW)
        self.assertTrue(all(not path.exists() for path in frames))
        self.assertIsNotNone(probe_video(helpers.FFPROBE, self._local(helpers.YESTERDAY, "blink_front")))

    def test_keeps_frames_through_mount_outage_and_replacement(self) -> None:
        settings = helpers.make_settings(self.tmp, delete_frames_after_video=True, require_live_mount=True)
        frames = helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        helpers.make_worker(settings, self.ha).run_once(now=helpers.NOW)
        self.assertTrue(all(path.exists() for path in frames))
        original = frames[0].read_bytes()
        frames[0].write_bytes(original + b"late replacement")

        ready = helpers.make_settings(self.tmp, delete_frames_after_video=True)
        ready.mount_root.mkdir(exist_ok=True)
        recovered = helpers.make_worker(ready, self.ha)
        recovered.run_once(now=helpers.NOW)
        self.assertEqual(frames[0].read_bytes(), original + b"late replacement")
        self.assertTrue(all(not path.exists() for path in frames[1:]))
        self.assertIsNotNone(probe_video(helpers.FFPROBE, self._dest(helpers.YESTERDAY, "blink_front")))

    def test_rotates_only_after_the_31st_local_video_and_skips_retired_frames(self) -> None:
        settings = helpers.make_settings(self.tmp, output_mode="local")
        worker = helpers.make_worker(settings, self.ha)
        oldest = helpers.TODAY - timedelta(days=31)
        helpers.make_frames(settings, oldest, "blink_front", 3)
        worker.run_once(now=helpers.NOW)
        original = self._local(oldest, "blink_front")
        encoded = original.read_bytes()
        for offset in range(1, 30):
            self._local(oldest + timedelta(days=offset), "blink_front").write_bytes(encoded)
        other_camera = self._local(oldest, "blink_other")
        other_camera.write_bytes(encoded)

        worker.run_once(now=helpers.NOW)
        self.assertTrue(original.exists())
        helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        worker.run_once(now=helpers.NOW)

        self.assertFalse(original.exists())
        self.assertTrue(other_camera.exists())
        self.assertTrue(self._local(oldest + timedelta(days=1), "blink_front").exists())
        self.assertTrue(self._local(helpers.YESTERDAY, "blink_front").exists())
        self.assertEqual(len(list(settings.out_dir.glob("*_blink_front.mp4"))), 30)

        helpers.make_worker(settings, self.ha).run_once(now=helpers.NOW)
        self.assertFalse(original.exists())

    def test_rotates_mount_videos_only_after_verified_publish(self) -> None:
        offline = helpers.make_settings(self.tmp, video_retention_days=1, require_live_mount=True)
        online = helpers.make_settings(self.tmp, video_retention_days=1)
        old_date = helpers.TODAY - timedelta(days=2)
        helpers.make_frames(online, old_date, "blink_front", 3)
        helpers.make_worker(online, self.ha).run_once(now=helpers.NOW)
        older = self._dest(old_date, "blink_front")
        self.assertTrue(older.exists())

        helpers.make_frames(offline, helpers.YESTERDAY, "blink_front", 3)
        helpers.make_worker(offline, self.ha).run_once(now=helpers.NOW)
        self.assertTrue(older.exists())
        self.assertTrue(self._local(helpers.YESTERDAY, "blink_front").exists())

        helpers.make_worker(online, self.ha).run_once(now=helpers.NOW)
        self.assertFalse(older.exists())
        self.assertTrue(self._dest(helpers.YESTERDAY, "blink_front").exists())

    def test_unlimited_video_retention_keeps_old_videos(self) -> None:
        settings = helpers.make_settings(self.tmp, output_mode="local", video_retention_days=0)
        old_date = helpers.TODAY - timedelta(days=45)
        helpers.make_frames(settings, old_date, "blink_front", 3)
        helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        helpers.make_worker(settings, self.ha).run_once(now=helpers.NOW)
        self.assertTrue(self._local(old_date, "blink_front").exists())

    def test_can_keep_frames_after_video(self) -> None:
        old_date = helpers.TODAY - timedelta(days=10)
        frames = helpers.make_frames(
            self.settings,
            old_date,
            "blink_front",
            3,
        )
        self.worker.run_once(now=helpers.NOW)
        self.assertTrue(all(frame.exists() for frame in frames))


if __name__ == "__main__":
    unittest.main()
