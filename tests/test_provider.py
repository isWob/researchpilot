from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from projects.researchpilot.provider import ChatClient


class ProviderTests(unittest.TestCase):
    def test_chat_client_compatible_roundtrip_to_local_server(self):
        observed = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                observed["path"] = self.path
                observed["authorization"] = self.headers.get("Authorization")
                observed["payload"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                body = json.dumps({"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": "local response"}}],
                    "usage": {"total_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            client = ChatClient(f"http://127.0.0.1:{server.server_port}/v1", "local-key",
                                "mock-model", timeout=5, retries=0)
            response = client.complete([{"role": "user", "content": "hello"}])
            self.assertEqual(response["message"]["content"], "local response")
            self.assertEqual(observed["path"], "/v1/chat/completions")
            self.assertEqual(observed["authorization"], "Bearer local-key")
            self.assertEqual(observed["payload"]["model"], "mock-model")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_remote_http_and_url_credentials_are_rejected(self):
        with self.assertRaises(ValueError):
            ChatClient("http://example.com/v1", "key", "model")
        with self.assertRaises(ValueError):
            ChatClient("https://user:pass@example.com/v1", "key", "model")


if __name__ == "__main__":
    unittest.main()
