"""App options and derived media paths."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Mapping


DEFAULT_OPTIONS: dict[str, Any] = {
    "capture_cameras": [],
    "capture_interval_minutes": 10,
    "output_mode": "mount",
    "media_mount_name": "truenas",
    "fps": 10,
    "min_frames": 12,
    "max_width": 0,
    "video_codec": "h264",
    "video_crf": 14,
    "video_retention_days": 30,
    "delete_frames_after_video": False,
    "retention_days": 7,
    "prune_frames": False,
    "scan_interval_minutes": 5,
    "encode_timeout_seconds": 120,
    "log_level": "info",
}

_CAMERA_ENTITY_RE = re.compile(r"camera\.[a-z0-9_]+")
_MOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_LOG_LEVELS = {"debug", "info", "warning", "error"}


def load_options_file(path: Path) -> Mapping[str, Any]:
    """Read Supervisor options.json, returning defaults if the file is absent."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("options.json must contain a JSON object")
    return data


def _option(options: Mapping[str, Any], key: str, expected: type) -> Any:
    value = options.get(key, DEFAULT_OPTIONS[key])
    if expected is bool:
        if not isinstance(value, bool):
            raise ValueError(f"Option {key!r} must be a boolean")
    elif expected is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"Option {key!r} must be an integer")
    elif not isinstance(value, expected):
        raise ValueError(f"Option {key!r} must be a {expected.__name__}")
    return value


@dataclass(frozen=True)
class Settings:
    media_mount_name: str = "truenas"
    output_mode: str = "mount"
    capture_cameras: tuple[str, ...] = ()
    capture_interval_minutes: int = 10
    fps: int = 10
    min_frames: int = 12
    max_width: int = 0
    video_codec: str = "h264"
    video_crf: int = 14
    video_retention_days: int = 30
    delete_frames_after_video: bool = False
    retention_days: int = 7
    prune_frames: bool = False
    scan_interval_minutes: int = 5
    encode_timeout_seconds: int = 120
    log_level: str = "info"
    base_dir: Path = Path("/media/blink_timelapse")
    media_root: Path = Path("/media")
    state_path: Path = Path("/data/state.json")
    require_live_mount: bool = True

    @classmethod
    def from_options(cls, options: Mapping[str, Any] | None) -> "Settings":
        options = options or {}
        settings = cls(
            media_mount_name=_option(options, "media_mount_name", str),
            output_mode=_option(options, "output_mode", str),
            capture_cameras=tuple(_option(options, "capture_cameras", list)),
            capture_interval_minutes=_option(options, "capture_interval_minutes", int),
            fps=_option(options, "fps", int),
            min_frames=_option(options, "min_frames", int),
            max_width=_option(options, "max_width", int),
            video_codec=_option(options, "video_codec", str),
            video_crf=_option(options, "video_crf", int),
            video_retention_days=_option(options, "video_retention_days", int),
            delete_frames_after_video=_option(options, "delete_frames_after_video", bool),
            retention_days=_option(options, "retention_days", int),
            prune_frames=_option(options, "prune_frames", bool),
            scan_interval_minutes=_option(options, "scan_interval_minutes", int),
            encode_timeout_seconds=_option(options, "encode_timeout_seconds", int),
            log_level=_option(options, "log_level", str),
        )
        settings.validate()
        return settings

    @property
    def frames_dir(self) -> Path:
        return self.base_dir / "frames"

    @property
    def out_dir(self) -> Path:
        return self.base_dir / "out"

    @property
    def mount_root(self) -> Path:
        return self.media_root / self.media_mount_name

    @property
    def dest_root(self) -> Path:
        return self.mount_root / "blink_timelapse"

    def validate(self) -> None:
        if any(
            not isinstance(camera, str) or not _CAMERA_ENTITY_RE.fullmatch(camera)
            for camera in self.capture_cameras
        ):
            raise ValueError("Option 'capture_cameras' must contain camera entity IDs")
        if len(set(self.capture_cameras)) != len(self.capture_cameras):
            raise ValueError("Option 'capture_cameras' must not contain duplicate entities")
        if not 1 <= self.capture_interval_minutes <= 60:
            raise ValueError("Option 'capture_interval_minutes' must be between 1 and 60")
        if self.output_mode not in ("local", "mount"):
            raise ValueError("Option 'output_mode' must be local or mount")
        if not isinstance(self.media_mount_name, str) or not _MOUNT_NAME_RE.fullmatch(
            self.media_mount_name
        ):
            raise ValueError(
                "Option 'media_mount_name' must use only letters, digits, and underscores"
            )
        if not 1 <= self.fps <= 60:
            raise ValueError("Option 'fps' must be between 1 and 60")
        if not 1 <= self.min_frames <= 100000:
            raise ValueError("Option 'min_frames' must be between 1 and 100000")
        if self.max_width and (not 16 <= self.max_width <= 3840 or self.max_width % 2):
            raise ValueError("Option 'max_width' must be 0 or an even number from 16 to 3840")
        if self.video_codec not in ("h264", "h265"):
            raise ValueError("Option 'video_codec' must be h264 or h265")
        if not 1 <= self.video_crf <= 51:
            raise ValueError("Option 'video_crf' must be between 1 and 51")
        if not 0 <= self.video_retention_days <= 3650:
            raise ValueError("Option 'video_retention_days' must be between 0 and 3650")
        if not 1 <= self.retention_days <= 3650:
            raise ValueError("Option 'retention_days' must be between 1 and 3650")
        if not 1 <= self.scan_interval_minutes <= 1440:
            raise ValueError("Option 'scan_interval_minutes' must be between 1 and 1440")
        if not 10 <= self.encode_timeout_seconds <= 3600:
            raise ValueError(
                "Option 'encode_timeout_seconds' must be between 10 and 3600"
            )
        if self.log_level not in _LOG_LEVELS:
            raise ValueError(
                "Option 'log_level' must be one of debug, info, warning, error"
            )
