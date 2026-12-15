"""Persistent time-lapse worker."""

from __future__ import annotations

from datetime import date, datetime
import logging
import os
import re
from pathlib import Path
import threading
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .media import (
    Frame,
    MediaError,
    daily_videos,
    encode_video,
    frame_identity,
    mount_is_live,
    probe_video,
    prune_frames,
    publish_video,
    scan_completed_frames,
    scan_completed_local_finals,
    sha256_file,
)
from .settings import Settings
from .state import StateStore


_LOGGER = logging.getLogger(__name__)
MOUNT_NOTIFICATION_ID = "blink_timelapse_mount_unavailable"


class Worker:
    def __init__(
        self,
        settings: Settings,
        state_store: StateStore,
        ha_api,
        *,
        ffmpeg_bin: str,
        ffprobe_bin: str,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.state_store = state_store
        self.ha = ha_api
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.stop_event = stop_event or threading.Event()
        self._state: dict | None = None
        self._dirty = False
        self._timezone: ZoneInfo | None = None
        self._timezone_origin_logged = False
        self._timezone_wait_logged = False

    def run_forever(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                _LOGGER.exception("Unexpected failure in the scan loop; retrying")
            interval_seconds = self.settings.scan_interval_minutes * 60
            if self.stop_event.wait(interval_seconds):
                break
        _LOGGER.info("Blink Time-Lapse worker stopped")

    def run_once(self, now: datetime | None = None) -> None:
        self._ensure_state()
        self._ensure_directories()
        timezone = self._resolve_timezone()
        if timezone is None:
            self._save_if_dirty()
            return

        if now is None:
            current = datetime.now(timezone)
        elif now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        else:
            current = now.astimezone(timezone)

        today = current.date()
        use_mount = self.settings.output_mode == "mount"
        mount_ready = use_mount and self._mount_ready()

        try:
            if mount_ready or not use_mount:
                self._clear_mount_notification()
            else:
                self._notify_mount_missing()

            frame_groups = scan_completed_frames(
                self.settings.frames_dir,
                today,
            )
            local_pairs = scan_completed_local_finals(
                self.settings.out_dir,
                today,
            )
            keys = sorted(set(frame_groups) | local_pairs)
            for frame_date, camera in keys:
                if self.stop_event.is_set():
                    break
                frames = frame_groups.get((frame_date, camera), [])
                try:
                    self._handle_pair(
                        frame_date,
                        camera,
                        frames,
                        mount_ready,
                        today,
                    )
                except Exception:
                    _LOGGER.exception(
                        "Unexpected failure processing %s %s",
                        frame_date.isoformat(),
                        camera,
                    )
                    try:
                        self._mark_error(
                            self._pair_key(frame_date, camera),
                            frame_date,
                            camera,
                            len(frames),
                            "unexpected worker error",
                        )
                    except Exception:
                        _LOGGER.exception("Could not record the worker failure")
            self._rotate_pending_videos(today)
        finally:
            self._save_if_dirty()

    def _ensure_state(self) -> None:
        if self._state is None:
            self._state = self.state_store.load(self.settings.media_mount_name)

    def _ensure_directories(self) -> None:
        self.settings.frames_dir.mkdir(parents=True, exist_ok=True)
        self.settings.out_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_timezone(self) -> ZoneInfo | None:
        if self._timezone is not None:
            return self._timezone

        timezone_name = self.ha.timezone()
        if timezone_name:
            try:
                self._timezone = ZoneInfo(timezone_name)
            except ZoneInfoNotFoundError:
                _LOGGER.warning(
                    "Home Assistant returned an unknown timezone: %s",
                    timezone_name,
                )
            else:
                if not self._timezone_origin_logged:
                    _LOGGER.info("Using Home Assistant timezone %s", timezone_name)
                    self._timezone_origin_logged = True
                return self._timezone

        if not self.ha.enabled:
            fallback_name = os.environ.get("TZ") or "UTC"
            try:
                self._timezone = ZoneInfo(fallback_name)
            except ZoneInfoNotFoundError:
                _LOGGER.warning("Unknown fallback timezone in TZ: %s", fallback_name)
            else:
                _LOGGER.warning(
                    "Home Assistant API is not configured; using timezone %s",
                    fallback_name,
                )
                return self._timezone

        if not self._timezone_wait_logged:
            _LOGGER.warning(
                "Could not determine the Home Assistant timezone; waiting before processing frames"
            )
            self._timezone_wait_logged = True
        return None

    def _mount_ready(self) -> bool:
        return mount_is_live(
            self.settings.mount_root,
            require_live_mount=self.settings.require_live_mount,
        )

    def _pair_key(self, frame_date: date, camera: str) -> str:
        return f"{frame_date.isoformat()}|{camera}"

    def _local_path(self, frame_date: date, camera: str) -> Path:
        return self.settings.out_dir / f"{frame_date.isoformat()}_{camera}.mp4"

    def _dest_path(self, frame_date: date, camera: str) -> Path:
        return (
            self.settings.dest_root
            / camera
            / f"{frame_date.isoformat()}.mp4"
        )

    @staticmethod
    def _pair_notification_id(frame_date: date, camera: str) -> str:
        return f"blink_timelapse_{frame_date.isoformat()}_{camera}"

    def _handle_pair(
        self,
        frame_date: date,
        camera: str,
        frames: list[Frame],
        mount_ready: bool,
        today: date,
    ) -> None:
        date_iso = frame_date.isoformat()
        rotation = self._state["video_rotation"].get(self._rotation_key(camera), {})
        retired = rotation.get("retired_through")
        if isinstance(retired, str) and date_iso <= retired:
            return

        key = self._pair_key(frame_date, camera)
        frame_count = len(frames)
        state_pairs = self._state["pairs"]
        entry = state_pairs.get(key)
        local_path = self._local_path(frame_date, camera)
        dest_path = self._dest_path(frame_date, camera)
        local_exists = local_path.is_file()

        if (
            entry
            and entry.get("status") == "published"
            and entry.get("frame_count") == frame_count
            and self.settings.output_mode == "mount"
            and not local_exists
            and (not mount_ready or dest_path.is_file())
        ):
            self._clear_pair_notification(key, frame_date, camera)
            self._maybe_prune(
                frame_date,
                camera,
                frames,
                today,
                mount_ready,
                entry.get("published_sha256"),
            )
            return

        if (
            entry
            and entry.get("status") == "skipped"
            and entry.get("frame_count") == frame_count
            and frame_count < self.settings.min_frames
        ):
            return

        local_valid = local_exists and probe_video(self.ffprobe_bin, local_path) is not None

        if local_exists and not local_valid:
            _LOGGER.warning(
                "Local video is invalid and will be rebuilt if frames allow: %s",
                local_path,
            )

        if local_valid:
            if mount_ready:
                self._publish_local(
                    key,
                    frame_date,
                    camera,
                    frame_count,
                    local_path,
                    dest_path,
                    frames,
                    today,
                )
            else:
                self._mark_waiting(key, frame_date, camera, frame_count)
                if self.settings.output_mode == "local":
                    self._delete_encoded_inputs(key, local_path, frames)
            return

        if mount_ready and probe_video(self.ffprobe_bin, dest_path) is not None:
            _LOGGER.info(
                "Destination already has a valid video for %s %s",
                date_iso,
                camera,
            )
            if local_exists:
                self._remove_invalid_local(local_path)
            self._mark_published(
                key,
                frame_count,
                frame_date,
                camera,
                frames,
                today,
                mount_ready,
            )
            return

        if frame_count >= self.settings.min_frames and frames:
            inputs = {}
            if self.settings.delete_frames_after_video:
                for frame in frames:
                    name = frame.path.relative_to(self.settings.frames_dir).as_posix()
                    inputs[name] = frame_identity(frame.path)
            try:
                encode_video(
                    self.settings,
                    date_iso,
                    camera,
                    frames,
                    self.ffmpeg_bin,
                    self.ffprobe_bin,
                )
            except MediaError as exc:
                _LOGGER.error(
                    "Could not encode %s %s: %s",
                    date_iso,
                    camera,
                    exc,
                )
                self._mark_error(
                    key,
                    frame_date,
                    camera,
                    frame_count,
                    str(exc),
                )
                return

            if self.settings.output_mode == "local":
                self._record_video_save(frame_date, camera)
            self._set_pair_fields(
                key,
                encoded_inputs={
                    "frames": inputs,
                    "count": frame_count,
                    "sha256": sha256_file(local_path),
                } if inputs else None,
            )
            if inputs:
                self._save_if_dirty()

            if mount_ready:
                self._publish_local(
                    key,
                    frame_date,
                    camera,
                    frame_count,
                    local_path,
                    dest_path,
                    frames,
                    today,
                )
            else:
                self._mark_waiting(key, frame_date, camera, frame_count)
                if self.settings.output_mode == "local":
                    self._delete_encoded_inputs(key, local_path, frames)
            return

        if frame_count > 0:
            self._mark_skipped(
                key,
                frame_date,
                camera,
                frame_count,
            )
            return

        if local_exists:
            self._mark_error(
                key,
                frame_date,
                camera,
                frame_count,
                "local MP4 is invalid and there are no frames to rebuild it",
            )

    def _publish_local(
        self,
        key: str,
        frame_date: date,
        camera: str,
        frame_count: int,
        local_path: Path,
        dest_path: Path,
        frames: list[Frame],
        today: date,
    ) -> None:
        if not self._mount_ready():
            self._notify_mount_missing()
            self._mark_waiting(key, frame_date, camera, frame_count)
            return
        try:
            outcome = publish_video(self.ffprobe_bin, local_path, dest_path)
        except MediaError as exc:
            _LOGGER.error(
                "Could not publish %s %s: %s",
                frame_date.isoformat(),
                camera,
                exc,
            )
            self._mark_error(
                key,
                frame_date,
                camera,
                frame_count,
                str(exc),
            )
            return

        self._record_video_save(frame_date, camera)
        _LOGGER.info(
            "Published %s %s (%s)",
            frame_date.isoformat(),
            camera,
            outcome.status,
        )
        self._mark_published(
            key,
            frame_count,
            frame_date,
            camera,
            frames,
            today,
            mount_ready=True,
            published_sha256=outcome.sha256,
        )

    def _rotation_key(self, camera: str) -> str:
        root = "local" if self.settings.output_mode == "local" else self.settings.media_mount_name
        return f"{self.settings.output_mode}|{root}|{camera}"

    def _record_video_save(self, frame_date: date, camera: str) -> None:
        if not self.settings.video_retention_days:
            return
        record = self._state["video_rotation"].setdefault(self._rotation_key(camera), {})
        pending = record.get("pending")
        record["pending"] = max(pending if isinstance(pending, str) else "", frame_date.isoformat())
        self._dirty = True

    def _rotation_directory(self, camera: str) -> Path | None:
        if self.settings.output_mode == "local":
            paths = (self.settings.base_dir, self.settings.out_dir)
        else:
            if not self._mount_ready():
                return None
            paths = (self.settings.mount_root, self.settings.dest_root, self.settings.dest_root / camera)
        return None if any(path.is_symlink() for path in paths) else paths[-1]

    def _rotate_pending_videos(self, today: date) -> None:
        limit = self.settings.video_retention_days
        if not limit:
            return
        for key, record in self._state["video_rotation"].items():
            camera = key.rsplit("|", 1)[-1]
            if (
                self.stop_event.is_set() or not record.get("pending")
                or not re.fullmatch(r"[a-z0-9_]+", camera) or key != self._rotation_key(camera)
            ):
                continue
            try:
                self._rotate_camera_videos(camera, record, today, limit)
            except (OSError, ValueError) as exc:
                _LOGGER.warning("Could not rotate videos for %s: %s", camera, exc)

    def _rotate_camera_videos(self, camera: str, record: dict, today: date, limit: int) -> None:
        directory = self._rotation_directory(camera)
        if directory is None:
            return
        local_camera = camera if self.settings.output_mode == "local" else None
        videos = daily_videos(directory, local_camera, today)
        if len(videos) > limit:
            anchor = date.fromisoformat(record["pending"])
            anchor_path = videos.get(anchor)
            if anchor_path is None or probe_video(self.ffprobe_bin, anchor_path) is None:
                return

            retained = []
            for day in sorted(videos, reverse=True):
                if day == anchor or probe_video(
                    self.ffprobe_bin, videos[day], first_packet_only=True
                ) is not None:
                    retained.append(day)
                    if len(retained) == limit:
                        break
            expired = []
            if len(retained) == limit:
                expired = [day for day in sorted(videos) if day < retained[-1]]
            if expired:
                previous = record.get("retired_through")
                record["retired_through"] = max(
                    previous if isinstance(previous, str) else "", expired[-1].isoformat()
                )
                record["pending"] = retained[0].isoformat()
                self._dirty = True
                self._save_if_dirty()
                if self._dirty:
                    return

                for day in expired:
                    if self.stop_event.is_set() or self._rotation_directory(camera) != directory:
                        return
                    path = videos[day]
                    if not path.is_symlink():
                        path.unlink(missing_ok=True)
                        _LOGGER.info("Removed oldest daily video for %s: %s", camera, day)
        record.pop("pending", None)
        self._dirty = True

    def _mark_published(
        self,
        key: str,
        frame_count: int,
        frame_date: date,
        camera: str,
        frames: list[Frame],
        today: date,
        mount_ready: bool,
        published_sha256: str | None = None,
    ) -> None:
        self._set_pair_fields(
            key,
            status="published",
            frame_count=frame_count,
            published_sha256=published_sha256,
        )
        self._clear_pair_notification(key, frame_date, camera)
        self._maybe_prune(
            frame_date,
            camera,
            frames,
            today,
            mount_ready,
            published_sha256,
        )

    def _mark_waiting(
        self,
        key: str,
        frame_date: date,
        camera: str,
        frame_count: int,
    ) -> None:
        self._set_pair_fields(
            key,
            status="encoded",
            frame_count=frame_count,
        )
        self._clear_pair_notification(key, frame_date, camera)

    def _mark_skipped(
        self,
        key: str,
        frame_date: date,
        camera: str,
        frame_count: int,
    ) -> None:
        self._set_pair_fields(
            key,
            status="skipped",
            frame_count=frame_count,
        )
        if self._camera_is_active(camera):
            message = (
                f"Camera {camera} captured {frame_count} usable frames for "
                f"{frame_date.isoformat()}, below the minimum of "
                f"{self.settings.min_frames}. No video was built; frames kept."
            )
            self._notify_pair(
                key,
                frame_date,
                camera,
                "skipped",
                "Blink time-lapse failed",
                message,
            )
        else:
            self._clear_pair_notification(key, frame_date, camera)

    def _mark_error(
        self,
        key: str,
        frame_date: date,
        camera: str,
        frame_count: int,
        detail: str,
    ) -> None:
        self._set_pair_fields(
            key,
            status="error",
            frame_count=frame_count,
        )
        message = (
            f"Camera {camera} for {frame_date.isoformat()} failed to build or "
            f"publish its time-lapse: {detail}. Frames and local files are kept; "
            "the app will retry."
        )
        self._notify_pair(
            key,
            frame_date,
            camera,
            "error",
            "Blink time-lapse failed",
            message,
        )

    def _maybe_prune(
        self,
        frame_date: date,
        camera: str,
        frames: list[Frame],
        today: date,
        mount_ready: bool,
        published_sha256: str | None,
    ) -> None:
        destination = self._dest_path(frame_date, camera)
        if self.settings.delete_frames_after_video:
            if mount_ready and self._mount_ready():
                self._delete_encoded_inputs(self._pair_key(frame_date, camera), destination, frames)
            return
        if not (self.settings.prune_frames and mount_ready and frames and published_sha256):
            return
        if (today - frame_date).days <= self.settings.retention_days:
            return

        if not self._mount_ready():
            return
        deleted = prune_frames(self.ffprobe_bin, destination, frames, published_sha256)
        if deleted:
            _LOGGER.info(
                "Pruned %s frames for %s %s",
                deleted,
                frame_date.isoformat(),
                camera,
            )

    def _delete_encoded_inputs(self, key: str, video: Path, frames: list[Frame]) -> None:
        if not self.settings.delete_frames_after_video or not frames:
            return
        record = self._state["pairs"].get(key, {}).get("encoded_inputs")
        if not isinstance(record, dict):
            return
        source = record.get("frames")
        count = record.get("count")
        checksum = record.get("sha256")
        if not isinstance(source, dict) or not isinstance(count, int) or not isinstance(checksum, str):
            return

        covered = []
        for frame in frames:
            name = frame.path.relative_to(self.settings.frames_dir).as_posix()
            identity = source.get(name)
            if identity is not None and identity == frame_identity(frame.path):
                covered.append(frame)
        if not covered:
            return

        self._save_if_dirty()
        if self._dirty:
            return
        deleted = prune_frames(self.ffprobe_bin, video, covered, checksum, expected_frames=count)
        if deleted:
            _LOGGER.info("Removed %s source JPEGs after verifying %s", deleted, video.name)
        if deleted == len(covered):
            self._set_pair_fields(key, encoded_inputs=None)

    def _camera_is_active(self, camera: str) -> bool:
        if not self.ha.enabled:
            return False
        state = self.ha.get_entity_state(f"camera.{camera}")
        return state not in (None, "unavailable", "unknown")

    def _set_pair_fields(self, key: str, **fields) -> dict:
        entry = self._state["pairs"].setdefault(key, {})
        for name, value in fields.items():
            if entry.get(name) != value:
                entry[name] = value
                self._dirty = True
        return entry

    def _notify_pair(
        self,
        key: str,
        frame_date: date,
        camera: str,
        kind: str,
        title: str,
        message: str,
    ) -> None:
        if not self.ha.enabled:
            return
        entry = self._state["pairs"].get(key, {})
        if entry.get("notified_kind") == kind:
            return
        if self.ha.create_notification(
            self._pair_notification_id(frame_date, camera),
            title,
            message,
        ):
            self._set_pair_fields(key, notified_kind=kind)

    def _clear_pair_notification(
        self,
        key: str,
        frame_date: date,
        camera: str,
    ) -> None:
        entry = self._state["pairs"].get(key)
        if not entry or not entry.get("notified_kind"):
            return
        if not self.ha.enabled:
            return
        if self.ha.dismiss_notification(
            self._pair_notification_id(frame_date, camera)
        ):
            entry.pop("notified_kind", None)
            self._dirty = True

    def _notify_mount_missing(self) -> None:
        if self._state.get("mount_notified"):
            return
        if not self.ha.enabled:
            return
        message = (
            f"Blink time-lapse cannot publish because {self.settings.mount_root} "
            "is not a live mount. Encoding continues locally and publishing will "
            "retry; frames and local MP4s are kept."
        )
        if self.ha.create_notification(
            MOUNT_NOTIFICATION_ID,
            "Blink time-lapse mount unavailable",
            message,
        ):
            self._state["mount_notified"] = True
            self._dirty = True

    def _clear_mount_notification(self) -> None:
        if not self._state.get("mount_notified"):
            return
        if not self.ha.enabled:
            return
        if self.ha.dismiss_notification(MOUNT_NOTIFICATION_ID):
            self._state["mount_notified"] = False
            self._dirty = True

    def _remove_invalid_local(self, local_path: Path) -> None:
        try:
            local_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            _LOGGER.warning("Could not remove invalid local video %s: %s", local_path, exc)

    def _save_if_dirty(self) -> None:
        if not self._dirty or self._state is None:
            return
        try:
            self.state_store.save(self._state)
        except Exception:
            _LOGGER.exception("Could not save worker state")
        else:
            self._dirty = False
