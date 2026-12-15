from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import helpers
from app.settings import DEFAULT_OPTIONS, Settings, load_options_file


class SettingsTests(unittest.TestCase):
    def test_defaults(self) -> None:
        settings = Settings.from_options({})
        self.assertEqual(settings.media_mount_name, "")
        self.assertEqual(settings.fps, 10)
        self.assertEqual(settings.min_frames, 12)
        self.assertEqual(settings.max_width, 0)
        self.assertEqual(settings.video_crf, 14)
        self.assertEqual(settings.video_retention_days, 30)
        self.assertEqual(settings.video_codec, "h265")
        self.assertTrue(settings.delete_frames_after_video)
        self.assertEqual(settings.scan_interval_minutes, 5)
        self.assertEqual(settings.encode_timeout_seconds, 120)
        self.assertEqual(settings.log_level, "info")
        self.assertEqual(settings.frames_dir, Path("/media/blink_timelapse/frames"))
        self.assertEqual(settings.out_dir, Path("/media/blink_timelapse/out"))
        self.assertEqual(settings.output_mode, "local")

    def test_schema_defaults_are_complete(self) -> None:
        self.assertEqual(set(DEFAULT_OPTIONS), {
            "media_mount_name",
            "capture_cameras",
            "capture_interval_minutes",
            "output_mode",
            "fps",
            "min_frames",
            "max_width",
            "video_codec",
            "video_crf",
            "video_retention_days",
            "delete_frames_after_video",
            "scan_interval_minutes",
            "encode_timeout_seconds",
            "log_level",
        })

    def test_invalid_options_are_rejected(self) -> None:
        invalid = [
            {"media_mount_name": "not/a/name"},
            {"media_mount_name": "has space"},
            {"fps": 0},
            {"fps": 61},
            {"fps": True},
            {"min_frames": 0},
            {"max_width": -1},
            {"max_width": 3841},
            {"video_codec": "mjpeg"},
            {"video_crf": 0},
            {"video_crf": 52},
            {"video_retention_days": -1},
            {"scan_interval_minutes": 0},
            {"encode_timeout_seconds": 5},
            {"log_level": "trace"},
            {"delete_frames_after_video": "yes"},
        ]
        for options in invalid:
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    Settings.from_options(options)

    def test_capture_camera_options(self) -> None:
        self.assertEqual(Settings.from_options({}).capture_cameras, ())
        settings = Settings.from_options({
            "capture_cameras": ["camera.blink_front", "camera.blink_back"],
            "capture_interval_minutes": 15,
        })
        self.assertEqual(settings.capture_cameras, ("camera.blink_front", "camera.blink_back"))
        self.assertEqual(settings.capture_interval_minutes, 15)
        for invalid in ([42], ["binary_sensor.front"], ["camera.a/b"], ["camera.a", "camera.a"]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "capture_cameras"):
                Settings.from_options({"capture_cameras": invalid})

    def test_output_mode(self) -> None:
        self.assertEqual(Settings.from_options({}).output_mode, "local")
        with self.assertRaisesRegex(ValueError, "media_mount_name"):
            Settings.from_options({"output_mode": "mount"})
        settings = Settings.from_options({"output_mode": "mount", "media_mount_name": "media_share"})
        self.assertEqual(settings.mount_root, Path("/media/media_share"))
        self.assertEqual(settings.dest_root, Path("/media/media_share/blink_timelapse"))
        with self.assertRaisesRegex(ValueError, "output_mode"):
            Settings.from_options({"output_mode": "invalid"})

    def test_options_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "options.json"
            self.assertEqual(load_options_file(path), {})
            path.write_text(json.dumps({"fps": 15}), encoding="utf-8")
            self.assertEqual(load_options_file(path), {"fps": 15})
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_options_file(path)


if __name__ == "__main__":
    unittest.main()
