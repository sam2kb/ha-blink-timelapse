"""Schedule Blink still captures through Home Assistant."""

from __future__ import annotations

from datetime import datetime
import logging
import os
import threading
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ha_api import HomeAssistantApiError, HomeAssistantClient, HomeAssistantHttpError
from .settings import Settings


_LOGGER = logging.getLogger(__name__)
_CAMERA_SETTLE_SECONDS = 5
_CAMERA_STAGGER_SECONDS = 30
_CAPTURE_NOTIFICATION_ID = "blink_timelapse_capture_failures"


def capture_round(
    settings: Settings,
    ha: HomeAssistantClient,
    timezone: ZoneInfo,
    stop_event: threading.Event,
) -> dict[str, str]:
    settings.frames_dir.mkdir(parents=True, exist_ok=True)
    attempted = False
    captured = 0
    failures: dict[str, str] = {}
    for camera in settings.capture_cameras:
        if stop_event.is_set():
            return failures
        try:
            state = ha.get_entity_state(camera)
        except HomeAssistantHttpError as exc:
            failures[camera] = f"Home Assistant state lookup failed (HTTP {exc.status_code})"
            continue
        except HomeAssistantApiError:
            failures[camera] = "Home Assistant state lookup failed"
            continue
        if state is None:
            failures[camera] = "camera entity not found"
            continue
        if state in ("unavailable", "unknown"):
            failures[camera] = f"camera is {state}"
            continue
        if attempted and stop_event.wait(_CAMERA_STAGGER_SECONDS):
            return failures
        attempted = True
        if not ha.trigger_camera(camera):
            failures[camera] = "Blink trigger failed"
            continue
        if stop_event.wait(_CAMERA_SETTLE_SECONDS):
            return failures

        now = datetime.now(timezone)
        slug = camera.removeprefix("camera.")
        camera_dir = settings.frames_dir / slug
        final_path = camera_dir / f"{now:%Y%m%d}_{int(now.timestamp())}.jpg"
        staging_path = camera_dir / f".capture-{uuid4().hex}.jpg"
        try:
            camera_dir.mkdir(exist_ok=True)
            if not ha.save_snapshot(camera, str(staging_path)):
                failures[camera] = "Home Assistant snapshot failed"
                continue
            with staging_path.open("rb") as snapshot:
                if snapshot.read(2) != b"\xff\xd8":
                    failures[camera] = "Home Assistant snapshot was not a JPEG"
                    continue
            os.replace(staging_path, final_path)
            captured += 1
            _LOGGER.debug("Saved snapshot %s", final_path.name)
        except OSError as exc:
            _LOGGER.warning("Could not save snapshot for %s: %s", camera, exc)
            failures[camera] = "could not write the snapshot"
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
    return failures


def run_capture(
    settings: Settings,
    ha: HomeAssistantClient,
    stop_event: threading.Event,
) -> None:
    """Start on the next scheduled interval and skip rounds that would overlap."""
    interval = settings.capture_interval_minutes * 60
    _LOGGER.info(
        "Blink capture scheduled every %d minutes for %d cameras",
        settings.capture_interval_minutes,
        len(settings.capture_cameras),
    )
    previous: dict[str, str] = {}
    reported: dict[str, str] | None = None
    while not stop_event.wait(interval - (time.time() % interval)):
        timezone_name = None
        try:
            timezone_name = ha.timezone()
            if timezone_name:
                failures = capture_round(settings, ha, ZoneInfo(timezone_name), stop_event)
            else:
                failures = {"Capture": "Home Assistant timezone is unavailable"}
        except ZoneInfoNotFoundError:
            failures = {"Capture": f"Home Assistant timezone {timezone_name} is unavailable"}
        except Exception:
            _LOGGER.exception("Capture round failed; retrying at the next interval")
            failures = {"Capture": "Unexpected capture error. See the app log."}

        if stop_event.is_set():
            return
        for camera, reason in failures.items():
            if previous.get(camera) != reason:
                _LOGGER.warning("%s: %s", camera, reason)

        # Alert after two consecutive missed rounds and update the same alert
        # until the affected cameras recover.
        recurring = {
            camera: reason for camera, reason in failures.items()
            if camera in previous or (reported is not None and camera in reported)
        }
        try:
            if ha.enabled and recurring and recurring != reported:
                message = "\n".join(f"- {camera}: {reason}" for camera, reason in recurring.items())
                if ha.create_notification(
                    _CAPTURE_NOTIFICATION_ID,
                    "Blink Time-Lapse capture needs attention",
                    message,
                ):
                    reported = recurring
            elif ha.enabled and not recurring and (reported or (reported is None and not failures)):
                if ha.dismiss_notification(_CAPTURE_NOTIFICATION_ID):
                    reported = {}
        except Exception:
            _LOGGER.exception("Could not update the capture alert; will retry")
        previous = failures
