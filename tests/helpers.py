import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

# smallest valid JPEG header bytes are enough: we only sniff magic bytes
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
JPEG_URL = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()

FRAME_JSON = json.dumps({
    "description": "A person in a dark hoodie stands at the main gate.",
    "subjects": [{"kind": "person", "label": "person in dark hoodie", "activity": "testing the gate"}],
    "concern": "high", "concern_reason": "Someone is testing the gate at night.",
    "recommended_action": "Call security."})


class FakeAnthropic:
    """Local stand-in for the Messages API. Records requests; replies from a queue or a default."""

    def __init__(self, replies=None, status=200, code=""):
        self.requests, self.replies, self.status, self.code = [], list(replies or []), status, code
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append({"body": body, "key": self.headers.get("x-api-key")})
                text = outer.replies.pop(0) if outer.replies else FRAME_JSON
                self.send_response(outer.status)
                self.send_header("content-type", "application/json")
                self.end_headers()
                openai = self.path.endswith("/chat/completions")
                outer.requests[-1]["auth"] = self.headers.get("authorization")
                if outer.status == 200 and openai:
                    self.wfile.write(json.dumps({"choices": [{"message": {"content": text}}]}).encode())
                elif outer.status == 200:
                    self.wfile.write(json.dumps({"content": [{"type": "text", "text": text}]}).encode())
                else:
                    self.wfile.write(json.dumps({"error": {"message": "nope", "code": outer.code}}).encode())

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1/messages"
        self.openai_url = f"http://127.0.0.1:{self.httpd.server_port}/v1/chat/completions"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
