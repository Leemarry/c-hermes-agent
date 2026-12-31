import json
import os
import tempfile
import time
import unittest
from pathlib import Path
import sys
from unittest.mock import Mock

import httpx

import sse_bridge
sys.path.insert(0, str(Path(__file__).parent / "doubao-sync"))
import inbox


class ConnectorTests(unittest.TestCase):
    def test_sse_listener_forwards_only_valid_drawer_events(self):
        event = {
            "event_type": "asset.updated",
            "drawer_id": "3b2c214d-2b27-4c25-9b94-f35f7336ed91",
            "context": {"asset_id": "504c94f7-5364-4018-b214-a017aa80ee75"},
        }
        forwarded = []

        def handler(request):
            if request.url.path == "/api/v1/events/stream":
                self.assertEqual(request.headers["authorization"], "Bearer dh_ag_test")
                self.assertNotIn("dh_ag_test", str(request.url))
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      text="event: connected\ndata: {}\n\nevent: drawer_event\ndata: "
                                           + json.dumps(event) + "\n\n")
            forwarded.append((request.url, request.content))
            return httpx.Response(204)

        sse_bridge.listen("https://hub.example", "dh_ag_test", "http://127.0.0.1:8765/events",
                          transport=httpx.MockTransport(handler))
        self.assertEqual(len(forwarded), 1)
        self.assertEqual(json.loads(forwarded[0][1]), event)

    def test_sse_ignores_connection_events_and_validates_asset_event(self):
        rows = [
            "event: connected", 'data: {"event_type":"system.connected"}', "",
            "event: drawer_event",
            'data: {"event_type":"asset.updated","drawer_id":"3b2c214d-2b27-4c25-9b94-f35f7336ed91",',
            'data: "context":{"asset_id":"504c94f7-5364-4018-b214-a017aa80ee75"}}', "",
        ]
        result = list(sse_bridge.events(rows))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["event_type"], "asset.updated")

    def test_sse_rejects_public_plain_http_and_remote_callback(self):
        with self.assertRaises(ValueError):
            sse_bridge.endpoint("http://hub.example", callback=True)
        with self.assertRaises(ValueError):
            sse_bridge.endpoint("https://agent.example/hook", callback=True)

    def test_export_folder_uploads_once_and_only_text(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "notes.md").write_text("# approved\n", encoding="utf-8")
            os.utime(root / "notes.md", (time.time() - 5, time.time() - 5))
            (root / "large.txt").write_bytes(b"x" * (inbox.LIMIT + 1))
            (root / "image.png").write_bytes(b"png")
            posted = []

            class Api:
                def post(self, url, files):
                    posted.append((url, files["file"][0]))
                    return Mock(raise_for_status=lambda: None, json=lambda: {"drawer_id": str(drawer)})

            drawer = "3b2c214d-2b27-4c25-9b94-f35f7336ed91"
            db = inbox.sqlite3.connect(root / "state.sqlite")
            try:
                inbox.batches(root, db, Api(), drawer)
                inbox.batches(root, db, Api(), drawer)
            finally:
                db.close()
            self.assertEqual(posted, [(f"drawers/{drawer}/assets", "notes.md")])

    def test_inbox_rejects_outside_http(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            with self.assertRaises(ValueError):
                inbox.watch(folder, "http://hub.example", "token",
                            "3b2c214d-2b27-4c25-9b94-f35f7336ed91", True)


if __name__ == "__main__":
    unittest.main()
