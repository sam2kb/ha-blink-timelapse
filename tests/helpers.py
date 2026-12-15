from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = PROJECT_ROOT / "blink_timelapse"
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.settings import Settings  # noqa: E402
from app.state import StateStore  # noqa: E402
from app.worker import Worker  # noqa: E402


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

TODAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 0, 10, tzinfo=timezone.utc)
YESTERDAY = date(2026, 12, 14)


class FakeHomeAssistant:
    def __init__(
        self,
        *,
        enabled: bool = True,
        timezone_name: str = "UTC",
        states: dict[str, str] | None = None,
    ) -> None:
        self.enabled = enabled
        self.timezone_name = timezone_name
        self.states = states or {}
        self.notifications: list[dict[str, str]] = []
        self.dismissed: list[str] = []

    def timezone(self) -> str | None:
        return self.timezone_name

    def get_entity_state(self, entity_id: str) -> str | None:
        return self.states.get(entity_id)

    def create_notification(
        self,
        notification_id: str,
        title: str,
        message: str,
    ) -> bool:
        self.notifications.append(
            {
                "id": notification_id,
                "title": title,
                "message": message,
            }
        )
        return True

    def dismiss_notification(self, notification_id: str) -> bool:
        self.dismissed.append(notification_id)
        return True


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "media_mount_name": "media_share",
        "output_mode": "mount",
        "video_codec": "h264",
        "fps": 10,
        "min_frames": 3,
        "max_width": 1280,
        "delete_frames_after_video": False,
        "scan_interval_minutes": 5,
        "encode_timeout_seconds": 60,
        "log_level": "info",
        "base_dir": tmp_path / "base",
        "media_root": tmp_path / "media",
        "state_path": tmp_path / "data" / "state.json",
        "require_live_mount": False,
    }
    values.update(overrides)
    return Settings(**values)


def make_worker(
    settings: Settings,
    ha: FakeHomeAssistant | None = None,
) -> Worker:
    if not FFMPEG or not FFPROBE:
        raise unittest.SkipTest("ffmpeg and ffprobe are required")
    return Worker(
        settings,
        StateStore(settings.state_path),
        ha or FakeHomeAssistant(),
        ffmpeg_bin=FFMPEG,
        ffprobe_bin=FFPROBE,
    )


def make_frames(
    settings: Settings,
    frame_date: date,
    camera: str,
    count: int,
    *,
    size: str = "64x48",
) -> list[Path]:
    if not FFMPEG:
        raise unittest.SkipTest("ffmpeg is required")

    settings.frames_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    base_epoch = int(
        datetime(
            frame_date.year,
            frame_date.month,
            frame_date.day,
            tzinfo=timezone.utc,
        ).timestamp()
    )

    with tempfile.TemporaryDirectory() as temporary:
        temp_dir = Path(temporary)
        pattern = temp_dir / "generated_%06d.jpg"
        subprocess.run(
            [
                FFMPEG,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=size={size}:rate=10",
                "-frames:v",
                str(count),
                str(pattern),
            ],
            check=True,
        )
        for index in range(1, count + 1):
            source = temp_dir / f"generated_{index:06d}.jpg"
            destination = settings.frames_dir / (
                f"{frame_date.strftime('%Y%m%d')}_{camera}_"
                f"{base_epoch + index * 600}.jpg"
            )
            shutil.copyfile(source, destination)
            created.append(destination)
    return created


def load_state(settings: Settings) -> dict:
    return json.loads(settings.state_path.read_text(encoding="utf-8"))


def add_zero_byte_frame(
    settings: Settings,
    frame_date: date,
    camera: str,
    epoch: int,
) -> Path:
    path = settings.frames_dir / (
        f"{frame_date.strftime('%Y%m%d')}_{camera}_{epoch}.jpg"
    )
    path.touch()
    return path


def add_corrupt_frame(
    settings: Settings,
    frame_date: date,
    camera: str,
    epoch: int,
) -> Path:
    path = settings.frames_dir / (
        f"{frame_date.strftime('%Y%m%d')}_{camera}_{epoch}.jpg"
    )
    path.write_bytes(b"this is not a jpeg")
    return path
