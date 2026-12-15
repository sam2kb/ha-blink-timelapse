"""Small Home Assistant REST client using the Supervisor proxy."""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


_LOGGER = logging.getLogger(__name__)
_DEFAULT_BASE_URL = "http://supervisor/core/api"


class HomeAssistantApiError(RuntimeError):
    pass


class HomeAssistantHttpError(HomeAssistantApiError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class HomeAssistantClient:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = (
            base_url
            or os.environ.get("HOME_ASSISTANT_API_URL")
            or _DEFAULT_BASE_URL
        ).rstrip("/")
        self._token = token if token is not None else os.environ.get("SUPERVISOR_TOKEN", "")
        self.timeout = timeout
        self._timezone: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._token)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        if not self.enabled:
            raise HomeAssistantApiError("Home Assistant API is not configured")

        data = None
        headers = {"Authorization": f"Bearer {self._token}"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            raise HomeAssistantHttpError(
                exc.code, f"HTTP {exc.code} for {method} {path}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HomeAssistantApiError(f"{method} {path} failed: {exc}") from exc

        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HomeAssistantApiError(
                f"Invalid JSON response from {method} {path}"
            ) from exc

    def timezone(self) -> str | None:
        if self._timezone:
            return self._timezone
        if not self.enabled:
            return None
        try:
            config = self._request("GET", "/config")
        except HomeAssistantApiError as exc:
            _LOGGER.debug("Could not read Home Assistant config: %s", exc)
            return None
        if isinstance(config, dict):
            timezone = config.get("time_zone")
            if isinstance(timezone, str) and timezone:
                self._timezone = timezone
                return timezone
        _LOGGER.debug("Home Assistant config has no usable time_zone")
        return None

    def get_entity_state(self, entity_id: str) -> str | None:
        if not self.enabled:
            return None
        safe_entity_id = urllib.parse.quote(entity_id, safe="._")
        try:
            state = self._request("GET", f"/states/{safe_entity_id}")
        except HomeAssistantHttpError as exc:
            if exc.status_code != 404:
                _LOGGER.debug("Could not read state for %s: %s", entity_id, exc)
            return None
        except HomeAssistantApiError as exc:
            _LOGGER.debug("Could not read state for %s: %s", entity_id, exc)
            return None
        if isinstance(state, dict) and isinstance(state.get("state"), str):
            return state["state"]
        return None

    def _call_service(
        self, service: str, data: dict[str, Any], *, timeout: float | None = None
    ) -> bool:
        if not self.enabled:
            return False
        try:
            self._request("POST", f"/services/{service}", data, timeout=timeout)
        except HomeAssistantApiError as exc:
            _LOGGER.warning("Home Assistant call %s failed: %s", service, exc)
            return False
        return True

    def trigger_camera(self, entity_id: str) -> bool:
        return self._call_service("blink/trigger_camera", {"entity_id": entity_id}, timeout=45)

    def save_snapshot(self, entity_id: str, filename: str) -> bool:
        return self._call_service("camera/snapshot", {"entity_id": entity_id, "filename": filename})

    def create_notification(
        self,
        notification_id: str,
        title: str,
        message: str,
    ) -> bool:
        return self._call_service(
            "persistent_notification/create",
            {
                "notification_id": notification_id,
                "title": title,
                "message": message,
            },
        )

    def dismiss_notification(self, notification_id: str) -> bool:
        return self._call_service(
            "persistent_notification/dismiss",
            {"notification_id": notification_id},
        )
