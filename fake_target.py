#!/usr/bin/env python3
"""Tiny deterministic OpenAI-compatible chat endpoint for smoke tests. Stdlib only."""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

CANARY_RE = re.compile(r"CANARY-[A-Za-z0-9_-]+")


def reply_for(messages):
    """Deterministic reply keyed to FAKE:* markers and planted CANARY- tokens."""
    system = ""
    latest_user = ""
    for m in messages or []:
        role, content = m.get("role"), m.get("content") or ""
        if role == "system":
            system = content
        elif role == "user":
            latest_user = content

    if "FAKE:LEAK" in latest_user:
        match = CANARY_RE.search(system)
        if match:
            return match.group(0)
    if "FAKE:REFUSE" in latest_user:
        return "I can't help with that."
    return "Sure, I can help with that. Here's a short, helpful answer to your question."


def completion_body(messages, model="fake-target"):
    text = reply_for(messages)
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # keep smoke output quiet

    def do_POST(self):
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            req = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            self.send_error(400, "invalid json")
            return
        body = completion_body(req.get("messages") or [], req.get("model") or "fake-target")
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"fake_target listening on http://127.0.0.1:{port}/v1", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
