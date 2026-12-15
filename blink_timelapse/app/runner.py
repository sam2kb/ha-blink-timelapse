"""App startup and long-running loop."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from pathlib import Path

from . import __version__
from .capture import run_capture
from .ha_api import HomeAssistantClient
from .media import find_video_tools, verify_encoder
from .settings import Settings, load_options_file
from .state import StateStore
from .worker import Worker


OPTIONS_PATH = Path("/data/options.json")
_LOGGER = logging.getLogger(__name__)


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
        force=True,
    )


def main() -> int:
    configure_logging("info")
    _LOGGER.info("Blink Time-Lapse %s starting", __version__)

    try:
        if not OPTIONS_PATH.exists():
            _LOGGER.warning(
                "Options file %s is missing; using defaults",
                OPTIONS_PATH,
            )
        options = load_options_file(OPTIONS_PATH)
        settings = Settings.from_options(options)
    except Exception as exc:
        _LOGGER.error("Could not load app options: %s", exc)
        return 1

    logging.getLogger().setLevel(settings.log_level.upper())
    _LOGGER.info("Video retention per camera: %s", settings.video_retention_days or "unlimited")
    _LOGGER.info(
        "Configuration: output_mode=%s mount=%s fps=%s min_frames=%s max_width=%s video_codec=%s video_crf=%s "
        "retention_days=%s prune_frames=%s scan_interval_minutes=%s",
        settings.output_mode,
        settings.media_mount_name,
        settings.fps,
        settings.min_frames,
        settings.max_width,
        settings.video_codec,
        settings.video_crf,
        settings.retention_days,
        settings.prune_frames,
        settings.scan_interval_minutes,
    )

    try:
        ffmpeg_bin, ffprobe_bin = find_video_tools()
        verify_encoder(ffmpeg_bin, settings.video_codec)
    except Exception as exc:
        _LOGGER.error("Video tooling check failed: %s", exc)
        return 1

    ha = HomeAssistantClient()
    if not ha.enabled:
        _LOGGER.warning(
            "SUPERVISOR_TOKEN is not set; Home Assistant notifications are disabled"
        )

    stop_event = threading.Event()

    def request_stop(_signum, _frame) -> None:
        _LOGGER.info("Shutdown requested")
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    worker = Worker(
        settings,
        StateStore(settings.state_path),
        ha,
        ffmpeg_bin=ffmpeg_bin,
        ffprobe_bin=ffprobe_bin,
        stop_event=stop_event,
    )
    if settings.capture_cameras:
        threading.Thread(
            name="blink-capture",
            target=run_capture,
            args=(settings, ha, stop_event),
            daemon=True,
        ).start()

    _LOGGER.info("Startup complete; watching for completed local days")
    worker.run_forever()
    return 0
