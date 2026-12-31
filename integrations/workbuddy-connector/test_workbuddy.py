import json
import unittest

import httpx

import workbuddy


class WorkbuddyTests(unittest.TestCase):
    def test_request_has_only_the_two_authorized_arguments(self):
        seen = []

        def handle(request):
            body = json.loads(request.content)
            seen.append(request)
            self.assertEqual(request.headers["authorization"], "Bearer secret")
            self.assertEqual(set(body["params"]["arguments"]), {"drawer_id", "prompt"})
            text = json.dumps({"content": "answer", "citations": [], "status": "ok"})
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                "result": {"isError": False, "content": [{"type": "text", "text": text}]}})

        result = workbuddy.ask("https://hub.example", "secret",
            "3b2c214d-2b27-4c25-9b94-f35f7336ed91", "question",
            transport=httpx.MockTransport(handle))
        self.assertEqual(result["content"], "answer")
        self.assertEqual(len(seen), 1)

    def test_refuses_cleartext_remote_redirect_and_oversized_prompt(self):
        for hub in ("http://hub.example", "https://user:pw@hub.example"):
            with self.assertRaises(ValueError):
                workbuddy.ask(hub, "secret", "3b2c214d-2b27-4c25-9b94-f35f7336ed91", "q")
        with self.assertRaises(ValueError):
            workbuddy.ask("https://hub.example", "secret",
                "3b2c214d-2b27-4c25-9b94-f35f7336ed91", "x" * 2001)

    def test_mcp_error_is_rejected(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
            "jsonrpc": "2.0", "id": 1,
            "result": {"isError": True, "content": [{"type": "text", "text": "denied"}]}}))
        with self.assertRaises(ValueError):
            workbuddy.ask("https://hub.example", "secret",
                "3b2c214d-2b27-4c25-9b94-f35f7336ed91", "q", transport=transport)


if __name__ == "__main__":
    unittest.main()
