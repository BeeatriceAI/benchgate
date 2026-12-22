import json, os, subprocess, sys, tempfile, threading, time, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
import benchgate as bg
import fake_server as fs
from http.server import ThreadingHTTPServer


def serve(busy):
    fs.BUSY = busy
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fs.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


class T(unittest.TestCase):
    def test_parse_metrics_sums_labels(self):
        m = bg.parse_metrics('# c\nvllm:num_requests_running{model="a"} 1\nvllm:num_requests_running{model="b"} 2\nx_total 3.5\n')
        self.assertEqual(m["vllm:num_requests_running"], 3.0)

    def test_gate_logic(self):
        self.assertIsNotNone(bg.busy_reason(None, None))
        idle = {bg.RUNNING: 0, bg.WAITING: 0}
        self.assertIsNotNone(bg.busy_reason({bg.RUNNING: 1, bg.WAITING: 0}, None))
        self.assertIsNone(bg.busy_reason(dict(idle, **{bg.PROMPT_TOK: 1100}), {bg.PROMPT_TOK: 1000}, own_prompt_tokens=100))
        self.assertIsNotNone(bg.busy_reason(dict(idle, **{bg.PROMPT_TOK: 9000}), {bg.PROMPT_TOK: 1000}, own_prompt_tokens=100))

    def test_prompts_defeat_cache(self):
        self.assertNotEqual(bg.make_prompt(10), bg.make_prompt(10))

    def test_run_idle_server(self):
        srv, url = serve(False)
        out = os.path.join(tempfile.mkdtemp(), "o.json")
        rc = bg.main(["run", "--base", url + "/v1", "--model", "m", "--metrics-url", url + "/metrics",
                      "--words", "10", "20", "--pause", "0", "--out", out])
        srv.shutdown()
        d = json.load(open(out))
        self.assertEqual(rc, 0)
        self.assertEqual([r["status"] for r in d["runs"]], ["ok", "ok"])
        self.assertIn("decode_tokens_per_s", d["runs"][0])

    def test_busy_server_defers_everything(self):
        srv, url = serve(True)
        out = os.path.join(tempfile.mkdtemp(), "o.json")
        rc = bg.main(["run", "--base", url + "/v1", "--model", "m", "--metrics-url", url + "/metrics",
                      "--words", "10", "--pause", "0", "--out", out])
        srv.shutdown()
        d = json.load(open(out))
        self.assertEqual(rc, 1)
        self.assertEqual(d["runs"][0]["status"], "deferred")

    def test_unreadable_metrics_fail_closed(self):
        srv, url = serve(False)
        out = os.path.join(tempfile.mkdtemp(), "o.json")
        bg.main(["run", "--base", url + "/v1", "--model", "m", "--metrics-url", "http://127.0.0.1:9/metrics",
                 "--words", "10", "--pause", "0", "--out", out])
        srv.shutdown()
        self.assertEqual(json.load(open(out))["runs"][0]["status"], "deferred")


if __name__ == "__main__":
    unittest.main()
