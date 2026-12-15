from __future__ import annotations

import struct
import unittest
from pathlib import Path

import yaml

import helpers
from app import __version__
from app.settings import DEFAULT_OPTIONS


APP_DIR = helpers.PROJECT_ROOT / "blink_timelapse"
REPO_ROOT = helpers.PROJECT_ROOT


class PackagingTests(unittest.TestCase):
    def test_app_manifest(self) -> None:
        config = yaml.safe_load((APP_DIR / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(config["name"], "Blink Time-Lapse")
        self.assertEqual(config["slug"], "blink_timelapse")
        self.assertEqual(config["version"], __version__)
        self.assertEqual(config["arch"], ["aarch64", "amd64"])
        self.assertFalse(config["init"])
        self.assertEqual(config["startup"], "application")
        self.assertEqual(
            config["map"],
            [{"type": "media", "read_only": False}],
        )
        self.assertTrue(config["homeassistant_api"])
        self.assertNotIn("ingress", config)
        self.assertNotIn("ports", config)
        self.assertNotIn("host_network", config)
        self.assertNotIn("privileged", config)
        self.assertEqual(config["options"], DEFAULT_OPTIONS)
        self.assertEqual(set(config["schema"]), set(DEFAULT_OPTIONS))

    def test_options_have_translations(self) -> None:
        config = yaml.safe_load((APP_DIR / "config.yaml").read_text(encoding="utf-8"))
        translations = yaml.safe_load(
            (APP_DIR / "translations" / "en.yaml").read_text(encoding="utf-8")
        )["configuration"]
        self.assertEqual(set(translations), set(config["schema"]))
        for option in config["schema"]:
            with self.subTest(option=option):
                self.assertTrue(translations[option]["name"])
                self.assertTrue(translations[option]["description"])

    def test_dockerfile_uses_pinned_ha_base_and_ffmpeg(self) -> None:
        dockerfile = (APP_DIR / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24", dockerfile)
        self.assertIn("apk add --no-cache ffmpeg", dockerfile)
        self.assertIn('CMD ["/command/with-contenv", "python3", "-m", "app"]', dockerfile)

    def test_repository_and_app_files_exist(self) -> None:
        for relative in (
            "repository.yaml",
            "README.md",
            "blink_timelapse/config.yaml",
            "blink_timelapse/app/__init__.py",
            "blink_timelapse/app/__main__.py",
            "blink_timelapse/README.md",
            "blink_timelapse/DOCS.md",
            "blink_timelapse/CHANGELOG.md",
            "blink_timelapse/icon.png",
            "blink_timelapse/logo.png",
            "blink_timelapse/translations/en.yaml",
        ):
            with self.subTest(relative=relative):
                self.assertTrue((REPO_ROOT / relative).is_file(), relative)

    def test_artwork_dimensions(self) -> None:
        for filename, expected in (
            ("icon.png", (128, 128)),
            ("logo.png", (250, 100)),
        ):
            data = (APP_DIR / filename).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), expected)

    def test_defaults_use_local_h265_and_verified_cleanup(self) -> None:
        config = yaml.safe_load((APP_DIR / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(config["options"]["capture_cameras"], [])
        self.assertTrue(config["options"]["delete_frames_after_video"])
        self.assertEqual(config["options"]["video_codec"], "h265")
        self.assertEqual(config["options"]["video_retention_days"], 30)
        self.assertEqual(config["options"]["output_mode"], "local")
        self.assertEqual(config["options"]["media_mount_name"], "")

    def test_no_old_shell_command_automation(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "home-assistant" / "shell_command.yaml").exists()
        )
        self.assertFalse(
            (
                REPO_ROOT
                / "home-assistant"
                / "automations"
                / "blink_timelapse_daily_publish.yaml"
            ).exists()
        )


if __name__ == "__main__":
    unittest.main()
