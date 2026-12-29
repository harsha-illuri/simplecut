"""A stand-in for llama-server's OpenAI-compatible chat endpoint, on 127.0.0.1."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeLlama:
    def __init__(self, respond, models: tuple[str, ...] = ("fake-model",), wishes: bool = False):
        """respond(payload, call_index) -> reply text. GET /v1/models lists `models`.
        Questions about the description's wishes get "none" and aren't counted, unless `wishes` is set."""
        self.respond = respond
        self.models = list(models)
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.rstrip("/") != "/v1/models":
                    self.send_response(404)
                    self.end_headers()
                    return
                out = json.dumps({"object": "list", "data": [{"id": m, "object": "model"} for m in outer.models]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asks = (body.get("response_format") or {}).get("json_schema", {}).get("name")
                if asks == "wishes" and not wishes:
                    text = json.dumps({"leave_out": [], "about": [], "open_on": [], "end_on": []})
                else:
                    with outer._lock:
                        outer.requests.append(body)
                        i = len(outer.requests) - 1
                    text = outer.respond(body, i)
                out = json.dumps({
                    "choices": [{"message": {"role": "assistant", "content": text}}],
                    "usage": {"prompt_tokens": 1200, "completion_tokens": 150},
                    "timings": {"prompt_per_second": 900.0, "predicted_per_second": 45.0},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()


def user_text(payload: dict) -> str:
    """All text parts of the user messages, joined."""
    out = []
    for m in payload["messages"]:
        c = m["content"]
        if isinstance(c, str):
            out.append(c)
        else:
            out += [p["text"] for p in c if p.get("type") == "text"]
    return "\n".join(out)
