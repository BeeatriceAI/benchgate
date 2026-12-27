"""Synthetic OpenAI-compatible server + Prometheus page for trying benchgate with no GPU.
Usage: python fake_server.py [port] [busy]   ('busy' makes /metrics report 3 more running requests).
It answers 20 tokens, or max_tokens if more than 256 are asked for, 5 ms apart. The page counts the requests that are
open and carries `benchgate_fake_server 1`, so that a trace of this server says that it is synthetic."""
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUSY = len(sys.argv) > 2 and sys.argv[2] == "busy"
LOCK = threading.Lock()
OPEN = ANSWERED = 0


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = ("benchgate_fake_server 1\nvllm:num_requests_running %d\nvllm:num_requests_waiting 0\n"
                "vllm:prompt_tokens_total %d\nvllm:generation_tokens_total 500\n" % (OPEN + (3 if BUSY else 0), 1000 + 100 * ANSWERED)).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        global OPEN, ANSWERED
        with LOCK:
            OPEN += 1
        try:
            self.answer()
        finally:
            with LOCK:
                OPEN -= 1
                ANSWERED += 1

    def answer(self):
        n = int(self.headers.get("Content-Length", 0)); req = json.loads(self.rfile.read(n))
        asked = req.get("max_tokens") or 0
        count = asked if asked > 256 else 20
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        time.sleep(0.05)
        for i in range(count):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": "tok "}}]}) + "\n\n").encode()); self.wfile.flush()
            time.sleep(0.005)
        self.wfile.write(("data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": count}}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8765), H).serve_forever()
