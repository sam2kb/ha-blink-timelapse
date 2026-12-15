"""Persistent worker state in /data."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any


_LOGGER = logging.getLogger(__name__)
STATE_VERSION = 1


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def fresh(self, media_mount_name: str) -> dict[str, Any]:
        return {
            "version": STATE_VERSION,
            "media_mount_name": media_mount_name,
            "pairs": {},
            "mount_notified": False,
            "video_rotation": {},
        }

    def load(self, media_mount_name: str) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.fresh(media_mount_name)
        except OSError as exc:
            _LOGGER.warning("Could not read state file %s: %s", self.path, exc)
            return self.fresh(media_mount_name)

        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            _LOGGER.warning("Ignoring invalid state file %s: %s", self.path, exc)
            return self.fresh(media_mount_name)

        if not isinstance(data, dict):
            _LOGGER.warning("Ignoring state file with non-object content: %s", self.path)
            return self.fresh(media_mount_name)

        state = self.fresh(media_mount_name)
        raw_rotation = data.get("video_rotation")
        if isinstance(raw_rotation, dict):
            state["video_rotation"] = {
                key: dict(value) for key, value in raw_rotation.items()
                if isinstance(key, str) and isinstance(value, dict)
            }

        old_mount = data.get("media_mount_name")
        if old_mount != media_mount_name:
            if old_mount:
                _LOGGER.info(
                    "Media mount changed from %s to %s; starting with fresh state",
                    old_mount,
                    media_mount_name,
                )
            return state

        raw_pairs = data.get("pairs")
        pairs: dict[str, dict[str, Any]] = {}
        if isinstance(raw_pairs, dict):
            for key, value in raw_pairs.items():
                if isinstance(key, str) and isinstance(value, dict):
                    pairs[key] = dict(value)

        state["pairs"] = pairs
        state["mount_notified"] = bool(data.get("mount_notified", False))
        return state

    def save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_name(self.path.name + ".tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, self.path)
