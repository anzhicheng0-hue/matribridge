#!/usr/bin/env python3
"""Local mock upstream for ordinary and streaming gateway tests."""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
COUNT = 0
ARGS = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            self._json(200, {"object": "list",
                             "data": [{"id": "deepseek-flash"}, {"id": "gpt-6-astra"}]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        global COUNT
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        with LOCK:
            COUNT += 1
            n = COUNT
        if ARGS.fail_every and n % ARGS.fail_every == 0:
            self._json(429, {"error": {"message": "rate limited by mock",
                                       "code": "new_api_error", "type": "rate_limit"}})
            return
        stream = bool(body.get("stream"))
        max_tokens = int(body.get("max_tokens") or 64)
        chunks = max(3, min(12, max_tokens // 16))
        if stream:
            time.sleep(ARGS.ttft)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for i in range(chunks):
                obj = {"choices": [{"delta": {"content": f"chunk{i} "}}]}
                payload = ("data: " + json.dumps(obj) + "\n\n").encode()
                self.wfile.write(f"{len(payload):X}\r\n".encode() + payload + b"\r\n")
                self.wfile.flush()
                time.sleep(ARGS.chunk_delay)
            tail = {"choices": [{"delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 59, "completion_tokens": chunks * 2,
                              "total_tokens": 59 + chunks * 2}}
            payload = ("data: " + json.dumps(tail) + "\n\ndata: [DONE]\n\n").encode()
            self.wfile.write(f"{len(payload):X}\r\n".encode() + payload + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        else:
            time.sleep(ARGS.ttft + 0.2)
            self._json(200, {
                "id": "mock", "model": body.get("model"),
                "choices": [{"message": {"role": "assistant", "content": "mock answer " * 20},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 59, "completion_tokens": 40, "total_tokens": 99},
            })


def main():
    global ARGS
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=18999)
    p.add_argument("--ttft", type=float, default=0.03)
    p.add_argument("--chunk-delay", dest="chunk_delay", type=float, default=0.01)
    p.add_argument("--fail-every", dest="fail_every", type=int, default=0)
    ARGS = p.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    srv.daemon_threads = True
    print(f"mock listening on http://127.0.0.1:{ARGS.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
