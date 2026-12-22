"""Regression tests for the 2026-12-22 reviews: ways the busy gate could call a busy or unknown server
idle, or save a request that measured nothing. Two describe behaviour that was already right on 0.1.0:
the error and empty page, and the run without a metrics URL."""
import contextlib, io, json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import benchgate as bg

IDLE = "vllm:num_requests_running 0\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total %d\n"
LLAMA = "llamacpp:requests_processing %d\nllamacpp:requests_deferred 0\nllamacpp:prompt_tokens_total 10\n"
TOK = {"choices": [{"delta": {"content": "tok "}}]}
USE = {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 2}}


class Server:
    """/metrics serves pages in order (the last one repeats); a chat request streams the given events."""
    def __init__(self, pages, events=(TOK, TOK, USE), broken_length=False):
        pages = list(pages)
        self.posts = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                page = pages.pop(0) if len(pages) > 1 else pages[0]
                self.send_response(200 if page is not None else 500)
                self.end_headers()
                self.wfile.write((page or "").encode())

            def do_POST(self):
                outer.posts += 1
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                if broken_length:
                    self.send_header("Content-Length", "99999")
                self.end_headers()
                for e in events:
                    self.wfile.write(("data: " + json.dumps(e) + "\n\n").encode())

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]


class T(unittest.TestCase):
    def bench(self, pages, *extra, words=("10",), **kw):
        s = Server(pages, **kw)
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            out = os.path.join(d, "o.json")
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics",
                          "--pause", "0", "--out", out, "--words"] + list(words) + list(extra))
            with open(out, encoding="utf-8") as f:
                return rc, json.load(f)["runs"], s

    def assertRefused(self, page):
        rc, runs, s = self.bench([page])
        self.assertEqual((rc, runs[0]["status"], s.posts), (1, "deferred", 0), page)

    def test_unknown_or_partial_metric_names_are_refused(self):
        self.assertRefused("sglang:num_running_reqs 5\n")
        self.assertRefused("vllm:num_requests_waiting 0\nvllm:prompt_tokens_total 5\n")
        self.assertRefused("vllm:num_requests_running 0\n")

    def test_error_page_and_empty_page_are_refused(self):
        self.assertRefused("<html>Bad gateway</html>\n")
        self.assertRefused("")

    def test_without_a_metrics_url_the_output_says_ungated(self):
        s = Server([""])
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            out = os.path.join(d, "o.json")
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--words", "10", "--pause", "0", "--out", out])
            with open(out, encoding="utf-8") as f:
                self.assertEqual((rc, json.load(f)["gated"]), (0, False))

    def test_nan_is_not_idle(self):
        self.assertRefused("vllm:num_requests_running NaN\nvllm:num_requests_waiting 0\n")

    def test_line_with_timestamp_or_brace_in_label_is_read(self):
        self.assertRefused('vllm:num_requests_running{m="a"} 3 1766400000000\nvllm:num_requests_waiting 0\n')
        self.assertRefused('vllm:num_requests_running{m="a}b"} 3\nvllm:num_requests_waiting 0\n')

    def test_llama_cpp_names_work(self):
        self.assertRefused(LLAMA % 2)
        rc, runs, _ = self.bench([LLAMA % 0])
        self.assertEqual((rc, runs[0]["status"]), (0, "ok"))

    def test_first_metrics_read_failing_does_not_switch_off_the_foreign_token_check(self):
        rc, runs, _ = self.bench([None, IDLE % 1000, IDLE % 1100, IDLE % 90000], words=("10", "20"))
        self.assertEqual([r["status"] for r in runs], ["ok", "deferred"])

    def test_users_arriving_during_a_request_mark_it_contaminated(self):
        rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, IDLE % 90000])
        self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"))

    def test_users_still_running_after_a_request_mark_it_contaminated(self):
        busy = "vllm:num_requests_running %d\nvllm:num_requests_waiting %d\nvllm:prompt_tokens_total 1900\n"
        for running, waiting in ((8, 4), (0, 1), (1, 0)):
            rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, busy % (running, waiting)], "--settle", "0.3")
            self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"), (running, waiting))

    def test_our_own_request_may_take_a_moment_to_leave_the_metrics(self):
        own = "vllm:num_requests_running 1\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total 1100\n"
        rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, own, IDLE % 1100])
        self.assertEqual((rc, runs[0]["status"]), (0, "ok"))

    def test_engine_restart_does_not_switch_off_the_token_check(self):
        rc, runs, _ = self.bench([IDLE % 900000, IDLE % 900000, IDLE % 100, IDLE % 100, IDLE % 50000], words=("10", "20"))
        self.assertEqual([r["status"] for r in runs], ["contaminated", "contaminated"])
        rc, runs, _ = self.bench([IDLE % 900000, IDLE % 900000, IDLE % 100, IDLE % 100, IDLE % 200], words=("10", "20"))
        self.assertEqual([r["status"] for r in runs], ["contaminated", "ok"])       # clean again from the new baseline

    def test_token_counter_that_disappears_or_is_not_a_number_is_not_clean(self):
        for tail in ("", "vllm:prompt_tokens_total NaN\n"):
            page = "vllm:num_requests_running 0\nvllm:num_requests_waiting 0\n" + tail
            rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, page])
            self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"), tail)

    def test_metrics_lost_during_a_request_do_not_count_as_a_clean_result(self):
        rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, None])
        self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"))

    def test_error_event_and_empty_stream_are_errors(self):
        for ev in ([{"error": {"message": "model overloaded"}}], [USE], []):
            rc, runs, _ = self.bench([IDLE % 0], events=ev)
            self.assertEqual((rc, runs[0]["status"]), (1, "error"), ev)

    def test_cut_connection_keeps_the_other_rows(self):
        rc, runs, _ = self.bench([IDLE % 0], words=("10", "20"), broken_length=True, events=[{"choices": [{"delta": None}]}])
        self.assertEqual([r["status"] for r in runs], ["error", "error"])


if __name__ == "__main__":
    unittest.main()
