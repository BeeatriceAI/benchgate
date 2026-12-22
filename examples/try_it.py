"""Try benchgate with no GPU: run it once against an idle fake server and once against a busy one.
The fake server returns synthetic tokens, so the timings mean nothing."""
import json, os, subprocess, sys, tempfile, threading
from http.server import ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_server

for state in ("idle", "busy"):
    fake_server.BUSY = state == "busy"
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake_server.H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % server.server_address[1]
    with tempfile.TemporaryDirectory() as folder:
        out = os.path.join(folder, "run.json")
        p = subprocess.run([sys.executable, os.path.join(HERE, "..", "benchgate.py"), "run", "--base", url + "/v1", "--model", "fake-model",
                            "--metrics-url", url + "/metrics", "--words", "150", "--pause", "0", "--out", out], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with open(out, encoding="utf-8") as f:
            run = json.load(f)["runs"][0]
    server.shutdown()
    server.server_close()
    print("%s server: exit %d, %s, %s" % (state, p.returncode, run["status"], run.get("reason") or
          "first token after %.3f s, %.1f tokens/s" % (run["ttft_s"], run["decode_tokens_per_s"])))
