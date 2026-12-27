"""Try benchgate with no GPU, against the fake server in this folder: once idle, once busy, and once with a user
who arrives while the benchmark runs. The fake server returns synthetic tokens, so the timings mean nothing."""
import json, os, re, subprocess, sys, tempfile, threading
from http.server import ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_server


def serve(busy):
    fake_server.BUSY = busy
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake_server.H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


def command(script, url, *options):
    return [sys.executable, os.path.join(HERE, "..", script)] + list(options) + [
        "--base", url + "/v1", "--model", "fake-model", "--metrics-url", url + "/metrics"]


for state in ("idle", "busy"):
    server, url = serve(state == "busy")
    with tempfile.TemporaryDirectory() as folder:
        out = os.path.join(folder, "run.json")
        p = subprocess.run(command("benchgate.py", url, "run", "--words", "150", "--pause", "0", "--out", out),
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with open(out, encoding="utf-8") as f:
            run = json.load(f)["runs"][0]
    server.shutdown()
    server.server_close()
    print("%s server: exit %d, %s, %s" % (state, p.returncode, run["status"], run.get("reason") or
          "first token after %.3f s, %.1f tokens/s" % (run["ttft_s"], run["decode_tokens_per_s"])))

# A second client, playing the user, sends one long request after the first result. tools/live_trace.py records
# every look at the metrics page and every decision, and checks the record. Its exit code 3 means: shown, but synthetic.
server, url = serve(False)
with tempfile.TemporaryDirectory() as folder:
    p = subprocess.run(command(os.path.join("tools", "live_trace.py"), url, "capture", "--server", "examples/fake_server.py",
                               "--trace", os.path.join(folder, "trace.jsonl"), "--out", os.path.join(folder, "run.json")),
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
server.shutdown()
server.server_close()
waited = re.search(r"while it was open: (\d+) deferral\(s\), (\d+) benchmark request\(s\) sent", p.stdout)
resumed = re.search(r"next result: request sent ([\d.]+) s after it ended", p.stdout)
if p.returncode != 3 or not (waited and resumed):
    sys.exit("a user arrives: deferral and resume were not shown\n" + p.stdout)
print("a user arrives: %s deferral(s) and %s benchmark request(s) while the user's request was open, next request %s s after it ended"
      % (waited.group(1), waited.group(2), resumed.group(1)))
print("all three ran against the fake server in examples/: synthetic, no result about any real server")
