from __future__ import annotations

from datetime import date
from pathlib import Path
import tempfile
import unittest

import helpers
from app.media import (
    FRAME_NAME_RE,
    encode_video,
    probe_video,
    mount_is_live,
    delete_verified_frames,
    scan_completed_frames,
    scan_completed_local_finals,
)


class ScanAndMountTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name)
        self.settings = helpers.make_settings(self.tmp)
        self.settings.frames_dir.mkdir(parents=True)
        self.settings.out_dir.mkdir(parents=True)

    def _frame(self, name: str, content: bytes = b"x") -> Path:
        path = self.settings.frames_dir / name
        path.write_bytes(content)
        return path

    def test_scan_groups_completed_nonempty_frames(self) -> None:
        self._frame("20261214_blink_front_200.jpg")
        self._frame("20261214_blink_front_100.jpg")
        self._frame("20261214_blink_front_150.jpg", b"")
        self._frame("20261214_BadCamera_300.jpg")
        self._frame("20261340_blink_front_100.jpg")
        self._frame("20261215_blink_front_100.jpg")
        self._frame("not-a-frame.jpg")

        groups = scan_completed_frames(
            self.settings.frames_dir,
            date(2026, 12, 15),
        )
        self.assertEqual(list(groups), [(date(2026, 12, 14), "blink_front")])
        frames = groups[(date(2026, 12, 14), "blink_front")]
        self.assertEqual([frame.epoch for frame in frames], [100, 200])
        self.assertTrue(all(FRAME_NAME_RE.match(frame.path.name) for frame in frames))

    def test_scan_local_finals_only_completed_dates(self) -> None:
        (self.settings.out_dir / "2026-12-14_blink_front.mp4").write_bytes(b"x")
        (self.settings.out_dir / "2026-12-15_blink_front.mp4").write_bytes(b"x")
        (self.settings.out_dir / "2026-12-14_other-camera.mp4").write_bytes(b"x")
        (self.settings.out_dir / "not-a-video.txt").write_bytes(b"x")
        (self.settings.out_dir / ".hidden.mp4").write_bytes(b"x")

        pairs = scan_completed_local_finals(
            self.settings.out_dir,
            date(2026, 12, 15),
        )
        self.assertEqual(pairs, {(date(2026, 12, 14), "blink_front")})

    @unittest.skipUnless(helpers.FFMPEG and helpers.FFPROBE, "FFmpeg tools are required")
    def test_native_dimensions_and_optional_width_cap(self) -> None:
        for size, max_width, expected in (
            ("1920x1080", 0, (1920, 1080)),
            ("1920x1080", 1281, (1280, 720)),
            ("65x49", 0, (66, 50)),
        ):
            with self.subTest(size=size, max_width=max_width):
                settings = helpers.make_settings(self.tmp, max_width=max_width)
                helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3, size=size)
                frames = scan_completed_frames(settings.frames_dir, helpers.TODAY)
                path = encode_video(
                    settings, helpers.YESTERDAY.isoformat(), "blink_front",
                    frames[(helpers.YESTERDAY, "blink_front")], helpers.FFMPEG, helpers.FFPROBE,
                )
                video = probe_video(helpers.FFPROBE, path, expected_frames=3)
                self.assertIsNotNone(video)
                self.assertEqual((video.width, video.height), expected)

    @unittest.skipUnless(helpers.FFMPEG and helpers.FFPROBE, "FFmpeg tools are required")
    def test_h265_is_verified_as_hevc(self) -> None:
        settings = helpers.make_settings(self.tmp, video_codec="h265", max_width=1)
        helpers.make_frames(settings, helpers.YESTERDAY, "blink_front", 3)
        date_and_camera = (helpers.YESTERDAY, "blink_front")
        frames = scan_completed_frames(settings.frames_dir, helpers.TODAY)[date_and_camera]
        path = encode_video(
            settings, helpers.YESTERDAY.isoformat(), "blink_front", frames,
            helpers.FFMPEG, helpers.FFPROBE,
        )
        video = probe_video(helpers.FFPROBE, path, expected_frames=3, expected_codec="hevc")
        self.assertIsNotNone(video)
        self.assertEqual((video.width, video.height), (16, 16))
        self.assertIsNone(probe_video(helpers.FFPROBE, path, expected_codec="h264"))

    def test_mount_check_rejects_plain_directory(self) -> None:
        self.assertFalse(
            mount_is_live(self.settings.mount_root, require_live_mount=True)
        )
        self.settings.mount_root.mkdir(parents=True)
        self.assertFalse(
            mount_is_live(self.settings.mount_root, require_live_mount=True)
        )
        self.assertTrue(
            mount_is_live(self.settings.mount_root, require_live_mount=False)
        )
        missing = self.tmp / "media" / "missing"
        self.assertFalse(mount_is_live(missing, require_live_mount=False))

    @unittest.skipUnless(helpers.FFPROBE, "ffprobe is required")
    def test_cleanup_refuses_missing_video(self) -> None:
        frame = self._frame("20261214_blink_front_100.jpg")
        from app.media import Frame

        frames = [
            Frame(
                date=date(2026, 12, 14),
                camera="blink_front",
                epoch=100,
                path=frame,
            )
        ]
        missing_destination = self.settings.dest_root / "blink_front" / "2026-12-14.mp4"
        self.assertEqual(
            delete_verified_frames(helpers.FFPROBE, missing_destination, frames, "unused"),
            0,
        )
        self.assertTrue(frame.exists())


if __name__ == "__main__":
    unittest.main()
