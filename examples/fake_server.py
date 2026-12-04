"""Synthetic OpenAI-compatible server + Prometheus page for trying benchgate with no GPU.
Usage: python fake_server.py [port] [busy]   ('busy' makes /metrics report running requests)."""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUSY = len(sys.argv) > 2 and sys.argv[2] == "busy"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = ("vllm:num_requests_running %d\nvllm:num_requests_waiting 0\n"
                "vllm:prompt_tokens_total 1000\nvllm:generation_tokens_total 500\n" % (3 if BUSY else 0)).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); req = json.loads(self.rfile.read(n))
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        time.sleep(0.05)
        for i in range(20):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": "tok "}}]}) + "\n\n").encode()); self.wfile.flush()
            time.sleep(0.005)
        self.wfile.write(("data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8765), H).serve_forever()
