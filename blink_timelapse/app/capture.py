"""Schedule Blink still captures through Home Assistant."""

from __future__ import annotations

from datetime import datetime
import logging
import os
import threading
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ha_api import HomeAssistantClient
from .settings import Settings


_LOGGER = logging.getLogger(__name__)
_CAMERA_SETTLE_SECONDS = 5
_CAMERA_STAGGER_SECONDS = 30


def capture_round(
    settings: Settings,
    ha: HomeAssistantClient,
    timezone: ZoneInfo,
    stop_event: threading.Event,
) -> None:
    settings.frames_dir.mkdir(parents=True, exist_ok=True)
    attempted = False
    captured = 0
    for camera in settings.capture_cameras:
        if stop_event.is_set():
            return
        if ha.get_entity_state(camera) in (None, "unavailable", "unknown"):
            _LOGGER.debug("Skipping unavailable camera %s", camera)
            continue
        if attempted and stop_event.wait(_CAMERA_STAGGER_SECONDS):
            return
        attempted = True
        if not ha.trigger_camera(camera):
            continue
        if stop_event.wait(_CAMERA_SETTLE_SECONDS):
            return

        now = datetime.now(timezone)
        slug = camera.removeprefix("camera.")
        camera_dir = settings.frames_dir / slug
        final_path = camera_dir / f"{now:%Y%m%d}_{int(now.timestamp())}.jpg"
        staging_path = camera_dir / f".capture-{uuid4().hex}.jpg"
        try:
            camera_dir.mkdir(exist_ok=True)
            if not ha.save_snapshot(camera, str(staging_path)):
                continue
            with staging_path.open("rb") as snapshot:
                if snapshot.read(2) != b"\xff\xd8":
                    _LOGGER.warning("Home Assistant did not return a JPEG for %s", camera)
                    continue
            os.replace(staging_path, final_path)
            captured += 1
            _LOGGER.debug("Saved snapshot %s", final_path.name)
        except OSError as exc:
            _LOGGER.warning("Could not save snapshot for %s: %s", camera, exc)
        finally:
            try:
                staging_path.unlink(missing_ok=True)
            except OSError as exc:
                _LOGGER.warning("Could not clean up snapshot for %s: %s", camera, exc)
    _LOGGER.info(
        "Saved %d snapshots from %d configured Blink cameras",
        captured,
        len(settings.capture_cameras),
    )


def run_capture(
    settings: Settings,
    ha: HomeAssistantClient,
    stop_event: threading.Event,
) -> None:
    """Start on the next scheduled interval and skip rounds that would overlap."""
    if not ha.enabled:
        _LOGGER.warning("Blink capture requires the Home Assistant API")
        return

    interval = settings.capture_interval_minutes * 60
    _LOGGER.info(
        "Blink capture scheduled every %d minutes for %d cameras",
        settings.capture_interval_minutes,
        len(settings.capture_cameras),
    )
    while not stop_event.wait(interval - (time.time() % interval)):
        try:
            timezone_name = ha.timezone()
            if not timezone_name:
                _LOGGER.warning("Waiting for the Home Assistant timezone before capturing Blink snapshots")
                continue
            capture_round(settings, ha, ZoneInfo(timezone_name), stop_event)
        except ZoneInfoNotFoundError:
            _LOGGER.warning("Home Assistant timezone %s is unavailable; skipping capture", timezone_name)
        except OSError as exc:
            _LOGGER.warning("Could not prepare Blink snapshot directory: %s", exc)
