from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest

import helpers
from app.ha_api import HomeAssistantClient, HomeAssistantHttpError


class HomeAssistantClientTests(unittest.TestCase):
    def test_rest_calls_against_http_server(self) -> None:
        records: list[tuple[str, str, str | None, object]] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args) -> None:
                pass

            def _send_json(self, payload, status: int = 200) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                records.append(
                    ("GET", self.path, self.headers.get("Authorization"), None)
                )
                if self.path == "/api/config":
                    self._send_json({"time_zone": "America/New_York"})
                elif self.path == "/api/states/camera.blink_front":
                    self._send_json({"state": "idle"})
                elif self.path == "/api/states/camera.missing":
                    self._send_json({"message": "not found"}, 404)
                elif self.path == "/api/states/camera.unauthorized":
                    self._send_json({"message": "unauthorized"}, 401)
                else:
                    self._send_json({"message": "not found"}, 404)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                records.append(
                    (
                        "POST",
                        self.path,
                        self.headers.get("Authorization"),
                        json.loads(raw.decode("utf-8")),
                    )
                )
                self._send_json([])

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        client = HomeAssistantClient(
            base_url=f"http://127.0.0.1:{server.server_address[1]}/api",
            token="test-token",
            timeout=2,
        )
        self.assertTrue(client.enabled)
        self.assertEqual(client.timezone(), "America/New_York")
        self.assertEqual(client.timezone(), "America/New_York")
        self.assertEqual(
            sum(1 for record in records if record[1] == "/api/config"),
            1,
        )
        self.assertEqual(client.get_entity_state("camera.blink_front"), "idle")
        self.assertIsNone(client.get_entity_state("camera.missing"))
        with self.assertRaises(HomeAssistantHttpError) as error:
            client.get_entity_state("camera.unauthorized")
        self.assertEqual(error.exception.status_code, 401)
        self.assertTrue(client.trigger_camera("camera.blink_front"))
        self.assertTrue(client.save_snapshot("camera.blink_front", "/media/snapshot.jpg"))
        posted = {path: body for method, path, _, body in records if method == "POST"}
        self.assertEqual(
            posted["/api/services/blink/trigger_camera"], {"entity_id": "camera.blink_front"}
        )
        self.assertEqual(posted["/api/services/camera/snapshot"], {
            "entity_id": "camera.blink_front", "filename": "/media/snapshot.jpg",
        })

        self.assertTrue(
            client.create_notification(
                "blink_test",
                "Test title",
                "Test message",
            )
        )
        create_record = records[-1]
        self.assertEqual(create_record[1], "/api/services/persistent_notification/create")
        self.assertEqual(
            create_record[3],
            {
                "notification_id": "blink_test",
                "title": "Test title",
                "message": "Test message",
            },
        )

        self.assertTrue(client.dismiss_notification("blink_test"))
        self.assertEqual(records[-1][1], "/api/services/persistent_notification/dismiss")
        self.assertEqual(records[-1][3], {"notification_id": "blink_test"})
        self.assertTrue(
            all(record[2] == "Bearer test-token" for record in records)
        )

    def test_disabled_without_token(self) -> None:
        client = HomeAssistantClient(token="")
        self.assertFalse(client.enabled)
        self.assertIsNone(client.timezone())
        self.assertFalse(
            client.create_notification("id", "title", "message")
        )


if __name__ == "__main__":
    unittest.main()
