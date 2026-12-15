"""Frame discovery, FFmpeg encoding, verified publishing, and pruning."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Sequence

from .settings import Settings


_LOGGER = logging.getLogger(__name__)
_FFPROBE_TIMEOUT_SECONDS = 60.0
VIDEO_ENCODERS = {"h264": ("libx264", "h264"), "h265": ("libx265", "hevc")}
_CAMERA_DIR_RE = re.compile(r"^[a-z0-9_]+$")
_CAMERA_FRAME_RE = re.compile(r"^(?P<date>\d{8})_(?P<epoch>\d+)\.jpg$")

FRAME_NAME_RE = re.compile(
    r"^(?P<date>\d{8})_(?P<camera>[a-z0-9_]+)_(?P<epoch>\d+)\.jpg$"
)
LOCAL_FINAL_NAME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})_(?P<camera>[a-z0-9_]+)\.mp4$"
)


class MediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class Frame:
    date: date
    camera: str
    epoch: int
    path: Path


@dataclass(frozen=True)
class VideoInfo:
    codec: str
    pix_fmt: str
    width: int
    height: int
    packets: int
    duration: float


@dataclass(frozen=True)
class PublishOutcome:
    status: str
    removed_local: bool
    size: int
    sha256: str


def scan_completed_frames(
    frames_dir: Path,
    today: date,
) -> dict[tuple[date, str], list[Frame]]:
    groups: dict[tuple[date, str], list[Frame]] = {}
    if not frames_dir.is_dir():
        return groups

    for camera_dir, entry in _iter_frame_entries(frames_dir):
        pattern = _CAMERA_FRAME_RE if camera_dir else FRAME_NAME_RE
        match = pattern.fullmatch(entry.name)
        if not match:
            continue
        try:
            if not entry.is_file(follow_symlinks=False) or entry.stat().st_size <= 0:
                continue
        except OSError:
            continue
        try:
            frame_date = datetime.strptime(match.group("date"), "%Y%m%d").date()
        except ValueError:
            continue
        if frame_date >= today:
            continue

        camera = camera_dir or match.group("camera")
        groups.setdefault((frame_date, camera), []).append(
            Frame(
                date=frame_date,
                camera=camera,
                epoch=int(match.group("epoch")),
                path=Path(entry.path),
            )
        )

    for frames in groups.values():
        frames.sort(key=lambda item: (item.epoch, item.path.name))
    return groups


def _iter_frame_entries(directory: Path, camera: str | None = None):
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if camera is None and _CAMERA_DIR_RE.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                    yield from _iter_frame_entries(Path(entry.path), entry.name)
                else:
                    yield camera, entry
    except OSError as exc:
        _LOGGER.warning("Could not scan frame directory %s: %s", directory, exc)


def scan_completed_local_finals(
    out_dir: Path,
    today: date,
) -> set[tuple[date, str]]:
    pairs: set[tuple[date, str]] = set()
    if not out_dir.is_dir():
        return pairs

    try:
        entries = list(os.scandir(out_dir))
    except OSError as exc:
        _LOGGER.warning("Could not scan output directory %s: %s", out_dir, exc)
        return pairs

    for entry in entries:
        match = LOCAL_FINAL_NAME_RE.match(entry.name)
        if not match:
            continue
        try:
            if not entry.is_file():
                continue
            output_date = datetime.strptime(match.group("date"), "%Y-%m-%d").date()
        except (OSError, ValueError):
            continue
        if output_date < today:
            pairs.add((output_date, match.group("camera")))
    return pairs


def daily_videos(
    directory: Path, camera: str | None, today: date,
) -> dict[date, Path]:
    """Read only final, app-named files for one camera."""
    videos = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            if camera is None:
                if not entry.name.endswith(".mp4"):
                    continue
                date_text = entry.name[:-4]
            else:
                match = LOCAL_FINAL_NAME_RE.fullmatch(entry.name)
                if not match or match.group("camera") != camera:
                    continue
                date_text = match.group("date")
            try:
                day = date.fromisoformat(date_text)
            except ValueError:
                continue
            if day.isoformat() == date_text and day < today and entry.is_file(follow_symlinks=False):
                videos[day] = Path(entry.path)
    return videos


def mount_is_live(mount_root: Path, require_live_mount: bool = True) -> bool:
    try:
        if not mount_root.is_dir():
            return False
        if require_live_mount:
            if os.stat(mount_root).st_dev == os.stat(mount_root.parent).st_dev:
                return False
        return True
    except OSError:
        return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(
    ffprobe_bin: str,
    path: Path,
    *,
    expected_frames: int | None = None,
    expected_codec: str | None = None,
    first_packet_only: bool = False,
    max_width: int | None = None,
    timeout: float = _FFPROBE_TIMEOUT_SECONDS,
) -> VideoInfo | None:
    if not path.is_file():
        return None

    command = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-count_packets",
        *(["-read_intervals", "%+#1"] if first_packet_only else []),
        "-show_entries",
        "stream=codec_name,pix_fmt,width,height,nb_read_packets:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        _LOGGER.debug("ffprobe failed for %s: %s", path, exc)
        return None
    if result.returncode != 0 or (result.stderr or "").strip():
        _LOGGER.debug(
            "ffprobe rejected %s: %s",
            path,
            (result.stderr or "").strip()[:500],
        )
        return None

    try:
        payload = json.loads(result.stdout)
        streams = payload["streams"]
        if not streams:
            return None
        stream = streams[0]
        codec = stream["codec_name"]
        pix_fmt = stream["pix_fmt"]
        width = int(stream["width"])
        height = int(stream["height"])
        packets = int(stream["nb_read_packets"])
        duration = float(payload["format"]["duration"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None

    if codec not in ("h264", "hevc") or pix_fmt != "yuv420p":
        return None
    if expected_codec is not None and codec != expected_codec:
        return None
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        return None
    if max_width is not None and width > max_width:
        return None
    if packets <= 0:
        return None
    if expected_frames is not None and packets != expected_frames:
        return None
    if not math.isfinite(duration) or duration <= 0:
        return None

    return VideoInfo(
        codec=codec,
        pix_fmt=pix_fmt,
        width=width,
        height=height,
        packets=packets,
        duration=duration,
    )


def encode_video(
    settings: Settings,
    date_iso: str,
    camera: str,
    frames: Sequence[Frame],
    ffmpeg_bin: str,
    ffprobe_bin: str,
) -> Path:
    if not frames:
        raise MediaError("no frames available")

    settings.out_dir.mkdir(parents=True, exist_ok=True)
    final_path = settings.out_dir / f"{date_iso}_{camera}.mp4"
    ordered_frames = sorted(frames, key=lambda item: (item.epoch, item.path.name))

    try:
        with tempfile.TemporaryDirectory(
            prefix=f".encode-{date_iso}-{camera}-",
            dir=str(settings.out_dir),
        ) as temp_directory:
            temp_dir = Path(temp_directory)
            for index, frame in enumerate(ordered_frames, start=1):
                staged = temp_dir / f"{index:06d}.jpg"
                try:
                    os.link(frame.path, staged)
                except OSError:
                    try:
                        shutil.copyfile(frame.path, staged)
                    except OSError as exc:
                        raise MediaError("could not stage frame files") from exc

            temp_output = temp_dir / "output.mp4"
            max_width = settings.effective_max_width
            width = f"min({max_width},iw)" if max_width else "iw"
            encoder, codec = VIDEO_ENCODERS[settings.video_codec]
            codec_options = ["-tag:v", "hvc1"] if settings.video_codec == "h265" else []
            minimum_dimension = 16 if settings.video_codec == "h265" else 2
            command = [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-framerate",
                str(settings.fps),
                "-start_number",
                "1",
                "-i",
                str(temp_dir / "%06d.jpg"),
                "-vf",
                (
                    f"scale=w='{width}':h=-1:flags=lanczos:"
                    "out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                    f"pad='max({minimum_dimension},ceil(iw/2)*2)':"
                    f"'max({minimum_dimension},ceil(ih/2)*2)'"
                ),
                "-pix_fmt",
                "yuv420p",
                "-color_range",
                "tv",
                "-colorspace",
                "bt709",
                "-c:v",
                encoder,
                *codec_options,
                "-preset",
                "medium",
                "-crf",
                str(settings.video_crf),
                "-movflags",
                "+faststart",
                "-an",
                str(temp_output),
            ]
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=settings.encode_timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                _LOGGER.error(
                    "ffmpeg timed out after %s seconds for %s %s",
                    settings.encode_timeout_seconds,
                    date_iso,
                    camera,
                )
                raise MediaError("ffmpeg timed out") from exc
            except OSError as exc:
                raise MediaError("could not run ffmpeg") from exc

            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                if stderr:
                    _LOGGER.error(
                        "ffmpeg failed for %s %s: %s",
                        date_iso,
                        camera,
                        stderr[-2000:],
                    )
                raise MediaError(f"ffmpeg exited with code {result.returncode}")

            if (
                probe_video(
                    ffprobe_bin,
                    temp_output,
                    expected_frames=len(ordered_frames),
                    expected_codec=codec,
                    max_width=max_width or None,
                )
                is None
            ):
                _LOGGER.error(
                    "Encoded video failed validation for %s %s",
                    date_iso,
                    camera,
                )
                raise MediaError("encoded video failed validation")

            os.replace(temp_output, final_path)
    except MediaError:
        raise
    except OSError as exc:
        raise MediaError(f"could not write local video: {exc}") from exc

    _LOGGER.info(
        "Encoded %s %s from %s frames",
        date_iso,
        camera,
        len(ordered_frames),
    )
    return final_path


def publish_video(
    ffprobe_bin: str,
    local_path: Path,
    dest_path: Path,
) -> PublishOutcome:
    try:
        if probe_video(ffprobe_bin, local_path) is None:
            raise MediaError("local video is missing or invalid")
        local_size = local_path.stat().st_size
        local_sha = sha256_file(local_path)

        if dest_path.exists():
            if not dest_path.is_file():
                raise MediaError("destination path exists but is not a file")
            if probe_video(ffprobe_bin, dest_path) is not None:
                dest_size = dest_path.stat().st_size
                dest_sha = sha256_file(dest_path)
                if dest_size != local_size or dest_sha != local_sha:
                    raise MediaError("destination has a different valid video; both copies kept")
                return PublishOutcome(
                    status="already_published",
                    removed_local=_remove_local(local_path),
                    size=local_size,
                    sha256=local_sha,
                )
            _LOGGER.warning(
                "Existing destination is invalid and will be replaced: %s",
                dest_path,
            )

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with local_path.open("rb") as source, tempfile.NamedTemporaryFile(
                mode="wb", dir=dest_path.parent, prefix=f".{dest_path.name}.",
                suffix=".part", delete=False,
            ) as target:
                temp_path = Path(target.name)
                shutil.copyfileobj(source, target, length=1024 * 1024)
                target.flush()
                try:
                    os.fsync(target.fileno())
                except OSError as exc:
                    _LOGGER.warning(
                        "fsync failed for %s; continuing after verification: %s",
                        temp_path,
                        exc,
                    )

            if temp_path.stat().st_size != local_size or sha256_file(temp_path) != local_sha:
                raise MediaError("copied file failed verification")
            os.replace(temp_path, dest_path)
            if dest_path.stat().st_size != local_size or sha256_file(dest_path) != local_sha:
                raise MediaError("destination file failed verification")
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError as exc:
                    _LOGGER.warning("Could not remove destination temp %s: %s", temp_path, exc)

        removed = _remove_local(local_path)
        return PublishOutcome(
            status="published",
            removed_local=removed,
            size=local_size,
            sha256=local_sha,
        )
    except MediaError:
        raise
    except OSError as exc:
        raise MediaError(f"publish failed: {exc}") from exc


def _remove_local(local_path: Path) -> bool:
    try:
        local_path.unlink()
        return True
    except OSError as exc:
        _LOGGER.warning("Could not remove local video %s: %s", local_path, exc)
        return False


def file_identity(path: Path, *, include_change_time: bool = False) -> list[int] | None:
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    identity = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    if include_change_time:
        identity.append(info.st_ctime_ns)
    return identity


def delete_verified_frames(
    ffprobe_bin: str,
    destination: Path,
    frames: Sequence[Frame],
    video_sha256: str,
    *,
    expected_frames: int | None = None,
) -> int:
    count = expected_frames if expected_frames is not None else len(frames)
    if probe_video(ffprobe_bin, destination, expected_frames=count) is None:
        _LOGGER.warning(
            "Keeping frames because the destination video is missing or invalid: %s",
            destination,
        )
        return 0

    try:
        if sha256_file(destination) != video_sha256:
            _LOGGER.warning("Keeping frames because the destination video changed: %s", destination)
            return 0
    except OSError as exc:
        _LOGGER.warning("Keeping frames because the destination could not be read: %s", exc)
        return 0

    deleted = 0
    for frame in frames:
        try:
            frame.path.unlink()
            deleted += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            _LOGGER.warning("Could not remove frame %s: %s", frame.path, exc)
    return deleted


def find_video_tools() -> tuple[str, str]:
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        raise RuntimeError("ffmpeg and ffprobe are required in the container image")
    return ffmpeg_bin, ffprobe_bin


def verify_encoder(ffmpeg_bin: str, video_codec: str) -> None:
    try:
        result = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"could not run ffmpeg: {exc}") from exc
    encoder, _ = VIDEO_ENCODERS[video_codec]
    if result.returncode != 0 or encoder not in (result.stdout or ""):
        raise RuntimeError(f"ffmpeg does not provide the {encoder} encoder")
