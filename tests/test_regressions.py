"""Regression tests for the 2026-12-22 reviews: ways the busy gate could call a busy or unknown server
idle, or save a request that measured nothing. Two describe behaviour that was already right on 0.1.0:
the error and empty page, and the run without a metrics URL."""
import contextlib, io, json, os, re, sys, tempfile, threading, time, unittest, urllib.error, warnings
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import benchgate as bg

IDLE = "vllm:num_requests_running 0\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total %d\n"
LLAMA = "llamacpp:requests_processing %d\nllamacpp:requests_deferred 0\nllamacpp:prompt_tokens_total 10\n"
TOK = {"choices": [{"delta": {"content": "tok "}}]}
USE = {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 2}}
COUNTED = re.compile(r"^(\S*(?:prompt_tokens\w*_total|input_length_sum)(?:\{.*\})? )(\d+)", re.M)


class Server:
    """/metrics serves pages in order (the last one repeats); a number stands for an answer with that status code
    and None for 500. The prompt token counters of a page that repeats grow by 100 with each request, as on a real
    server. A chat request streams the given events."""
    def __init__(self, pages, events=(TOK, TOK, USE), cut=False, promise=0, refuse=None):
        pages = list(pages)
        self.posts = 0
        self.page_keys = []         # the Authorization header of each read of /metrics
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                page = pages.pop(0) if len(pages) > 1 else pages[0]
                if page is pages[0] and isinstance(page, str):
                    outer.first = getattr(outer, "first", outer.posts)
                    page = COUNTED.sub(lambda m: "%s%d" % (m[1], int(m[2]) + 100 * (outer.posts - outer.first)), page)
                data = page.encode() if isinstance(page, str) else b""
                outer.page_keys.append(self.headers.get("Authorization"))
                self.send_response(page if isinstance(page, int) else 200 if page is not None else 500)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                outer.posts += 1
                self.rfile.read(int(self.headers["Content-Length"]))
                if refuse:
                    self.send_response(401, refuse)
                    self.end_headers()
                    return
                self.send_response(200)
                if promise:
                    self.send_header("Content-Length", str(promise))
                if cut:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for e in events:
                    data = e if isinstance(e, bytes) else ("data: " + json.dumps(e) + "\n\n").encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if cut else data)
                if cut == "inside":
                    self.wfile.write(b"50\r\ndata: {")       # says 80 bytes, sends 7, then closes

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]


class T(unittest.TestCase):
    def bench(self, pages, *extra, words=("10",), **kw):
        s = Server(pages, **kw)
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        # these tests count the reads of the page, and older code read it once: the second look has its own in test_review.py
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(bg, "look_again", lambda sample, seconds, first, *a: (None, first), create=True):
            out = os.path.join(d, "o.json")
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics",
                          "--pause", "0", "--out", out, "--words"] + list(words) + list(extra))
            with open(out, encoding="utf-8") as f:
                return rc, json.load(f)["runs"], s

    def assertRefused(self, page):
        rc, runs, s = self.bench([page])
        self.assertEqual((rc, runs[0]["status"], s.posts), (1, "deferred", 0), page)

    def test_a_busy_server_gets_no_request(self):
        for running, waiting in ((3, 0), (0, 1)):
            self.assertRefused("vllm:num_requests_running %d\nvllm:num_requests_waiting %d\nvllm:prompt_tokens_total 5\n" % (running, waiting))

    def test_prompt_answer_and_key_are_not_in_the_output(self):
        answer = {"choices": [{"delta": {"content": "SECRET-ANSWER"}}]}
        whole, cut = ({"error": {"message": "x" * n + " bad key example-key-123"}} for n in (0, 143))      # a reason ends at 200 characters
        for events, status in (([answer, answer, USE], "ok"), ([whole], "error"), ([cut], "error")):
            s = Server([IDLE % 0], events)
            self.addCleanup(s.srv.server_close)
            self.addCleanup(s.srv.shutdown)
            with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, BENCHGATE_KEY="example-key-123"), \
                    contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
                out = os.path.join(d, "o.json")
                bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics", "--words", "30",
                         "--pause", "0", "--out", out])
                with open(out, encoding="utf-8") as f:
                    text = f.read() + said.getvalue()
            self.assertIn('"status": "%s"' % status, text)
            for private in ("alfa bravo", "SECRET-ANSWER", "example-key-123", "exampl"):
                self.assertNotIn(private, text)

    def run_with_key(self, key, *extra, **kw):
        """(exit code, output file and everything printed) of one ungated request with this key."""
        s = Server([""], **kw)
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, BENCHGATE_KEY=key), \
                contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said), warnings.catch_warnings():
            warnings.simplefilter("ignore")             # see test_a_refused_request_is_closed
            out = os.path.join(d, "o.json")
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--words", "30", "--pause", "0", "--out", out] + list(extra))
            if not os.path.exists(out):
                return rc, said.getvalue(), s.posts
            with open(out, encoding="utf-8") as f:
                return rc, f.read() + said.getvalue(), s.posts

    def test_the_key_is_in_no_saved_error(self):
        """A line end after the key made Python itself quote it; a server can put it in the status line."""
        rc, text, _ = self.run_with_key("example-key-123\r\n")
        self.assertNotIn("example-key-123", text)
        self.assertIn('"status": "ok"', text)
        rc, text, _ = self.run_with_key("example-key-123", refuse="no access for example-key-123")
        self.assertNotIn("example-key-123", text)
        self.assertIn("no access for [key]", text)

    def test_a_key_with_a_quote_or_backslash_is_in_no_saved_error(self):
        """Python prints an error object with such characters escaped, so the key did not stand there word for word."""
        keys = ("exa'mple\"key-123", "example\\key-123", "exa\\'mple\\\\key/-123", "'example\"-key-123\\")
        for key in keys:
            said = "both ' and \" here, bad key %s, sorry" % key
            shapes = (said, {"message": said}, {"message": json.dumps({"detail": said})}, {"message": json.dumps(json.dumps(said)).replace("/", "\\/")})
            for n, error in enumerate(shapes):
                with self.subTest(key=key, shape=n):
                    _, text, _ = self.run_with_key(key, events=[{"error": error}])
                    self.assertIn("bad key", text)
                    self.assertNotIn("-123", text, "the key is in the output, escaped")
                    self.assertIn("[key]", text)
                    self.assertIn("sorry", text)            # and nothing after it is lost

    def test_a_refused_request_is_closed(self):
        """Newer Python versions print an unclosed one as a warning, with the server's text and so with the key."""
        with mock.patch.object(urllib.error.HTTPError, "close") as close:
            self.run_with_key("example-key-123", refuse="no access for example-key-123")
        self.assertTrue(close.called, "the refused request was left open")

    def test_a_key_that_cannot_be_sent_is_refused_and_not_shown(self):
        rc, text, posts = self.run_with_key("example\nkey-123")
        self.assertNotIn("key-123", text)
        self.assertEqual((rc, posts), (2, 0))

    def test_a_key_with_an_accent_is_refused_with_the_real_reason(self):
        rc, text, posts = self.run_with_key("ex\u00e1mple-key-123")
        self.assertIn("may hold only printable ASCII characters", text)
        self.assertNotIn("key-123", text)
        self.assertEqual((rc, posts), (2, 0))

    def test_a_key_file_with_a_byte_order_mark_works(self):
        """Some Windows editors put one at the start of the file."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "key.txt")
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write("example-key-123\n")
            rc, text, posts = self.run_with_key("", "--key-file", path)
        self.assertIn('"status": "ok"', text)
        self.assertNotIn("key-123", text)

    def test_a_key_file_in_utf_16_is_refused_without_a_traceback(self):
        """Older Windows PowerShell writes UTF-16 when a key is redirected to a file."""
        for encoding in ("utf-16", "utf-32"):
            with self.subTest(encoding=encoding), tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "key.txt")
                with open(path, "w", encoding=encoding) as f:
                    f.write("example-key-123\n")
                rc, text, posts = self.run_with_key("", "--key-file", path)
                self.assertEqual((rc, posts), (2, 0), text)
                self.assertIn("save the key file as UTF-8", text)
                self.assertNotIn("key-123", text)

    def test_an_empty_metrics_url_does_not_switch_the_gate_off(self):
        """`--metrics-url "$URL"` with URL unset must not run ungated against a shared server."""
        for value in ("", "  "):
            with self.subTest(value=value):
                rc, text, posts = self.run_with_key("", "--metrics-url", value)
                self.assertEqual((rc, posts), (2, 0), text)
                self.assertIn("--metrics-url was given an empty value", text)

    def test_an_empty_key_file_value_is_refused(self):
        for value in ("", "  "):
            with self.subTest(value=value):
                rc, text, posts = self.run_with_key("", "--key-file", value)
                self.assertEqual((rc, posts), (2, 0), text)
                self.assertIn("--key-file was given an empty value", text)

    def test_a_key_file_that_cannot_be_opened_is_refused_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            for path in (os.path.join(d, "no-such-file"), d):
                with self.subTest(path=os.path.basename(path)):
                    rc, text, posts = self.run_with_key("", "--key-file", path)
                    self.assertEqual((rc, posts), (2, 0), text)
                    self.assertIn("cannot read the key file", text)

    def test_unknown_or_partial_metric_names_are_refused(self):
        self.assertRefused("sglang:num_running_reqs 5\n")
        self.assertRefused("vllm:num_requests_waiting 0\nvllm:prompt_tokens_total 5\n")
        self.assertRefused("vllm:num_requests_running 0\nvllm:prompt_tokens_total 5\n")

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
        self.assertRefused("vllm:num_requests_running NaN\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total 5\n")

    def test_line_with_timestamp_or_brace_in_label_is_read(self):
        self.assertRefused('vllm:num_requests_running{m="a"} 3 %d\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total 5\n' % (time.time() * 1000))
        self.assertRefused('vllm:num_requests_running{m="a}b"} 3\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total 5\n')

    def test_the_value_of_a_line_with_timestamp_or_brace_in_label_is_read(self):
        """The test above also passes when such a line is skipped, because a page without it is refused."""
        for line in ('{m="a"} 3 %d' % (time.time() * 1000), '{m="a}b"} 3', " 3 %d" % (time.time() * 1000)):
            page = bg.parse_metrics("vllm:num_requests_running" + line + "\n")
            self.assertEqual(page.get("vllm:num_requests_running"), 3.0, line)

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
            rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, busy % (running, waiting)],
                                    *(("--settle", "0.3") if (running, waiting) == (1, 0) else ()))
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
        rc, runs, _ = self.bench([IDLE % 0], words=("10", "20"), cut="inside")
        self.assertEqual([r["status"] for r in runs], ["error", "error"])

    def test_an_answer_without_any_sign_of_its_end_is_an_error(self):
        half = b'data: {"choices": [{"delta": {"content": "to'
        running_usage = dict(TOK, usage={"prompt_tokens": 100, "completion_tokens": 1})     # some servers count along
        for how in (dict(cut="between", events=[TOK, TOK]), dict(promise=9999, events=[TOK, TOK]), dict(events=[TOK, half]),
                    dict(events=[TOK, dict(TOK, usage=None)]), dict(events=[running_usage]),
                    dict(events=[{"choices": [{"delta": {"content": "[DONE]"}, "finish_reason": None}]}])):
            rc, runs, _ = self.bench([IDLE % 0], **how)
            self.assertEqual((rc, runs[0]["status"]), (1, "error"), how)
            self.assertIn("no sign", runs[0]["reason"])

    def test_complete_answers_in_known_formats_are_ok(self):
        """The first two follow the vLLM and llama.cpp server source (read 2026-12-22); nothing is recorded from a server."""
        def ev(delta, finish=None, **kw):
            return dict({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}, **kw)
        usage, done = USE["usage"], b"data: [DONE]\n\n"
        formats = {
            "vLLM": [ev({"role": "assistant", "content": ""}), ev({"content": "a"}), ev({"content": "b"}, "length"), USE, done],
            "llama.cpp": [ev({"role": "assistant", "content": None}), ev({"content": "a"}), ev({}, "stop"), dict(USE, timings={}), done],
            "usage in the last chunk": [ev({"content": "a"}), ev({}, "stop", usage=usage), done],
            "no usage": [ev({"content": "a"}), ev({}, "stop"), done],
            "only DONE": [TOK, b"data:[DONE]\r\n\r\n"],
            "only finish_reason": [TOK, ev({}, "stop")],
            "only usage": [TOK, USE],
        }
        for name, events in formats.items():
            rc, runs, _ = self.bench([IDLE % 0], events=events)
            self.assertEqual((rc, runs[0]["status"]), (0, "ok"), (name, runs[0]))

    def test_an_event_with_a_null_delta_does_not_stop_the_program(self):
        rc, runs, _ = self.bench([IDLE % 0], words=("10", "20"), events=[{"choices": [{"delta": None}]}])
        self.assertEqual([r["status"] for r in runs], ["error", "error"])

    def test_an_event_of_an_unexpected_shape_does_not_stop_the_program(self):
        """Such an event is passed over; the rest of the answer still counts."""
        odd = [b"data: null\n\n", b'data: "text"\n\n', b"data: [1]\n\n", b"data: 7\n\n"]
        odd += [{"choices": c} for c in ([None], ["x"], {"a": 1}, "x", 7)]
        odd += [{"choices": [{"delta": "x"}]}, {"choices": [], "usage": "x"}, {"choices": [], "usage": [1]}]
        for event in odd:
            rc, runs, _ = self.bench([IDLE % 0], words=("10", "20"), events=[event, TOK, event, TOK, USE])
            self.assertEqual([(r["status"], r.get("completion_tokens")) for r in runs], [("ok", 2)] * 2, event)
            rc, runs, _ = self.bench([IDLE % 0], events=[TOK, event])
            self.assertEqual((rc, runs[0]["status"]), (1, "error"), event)      # it is no sign of the end

    def test_a_very_deeply_nested_event_does_not_stop_the_program(self):
        rc, runs, _ = self.bench([IDLE % 0], events=[TOK, b"data: " + b"[" * 200000 + b"\n\n", TOK, USE])
        self.assertEqual((rc, runs[0]["status"]), (0, "ok"))

    def test_a_quoted_done_line_ends_the_answer(self):
        rc, runs, _ = self.bench([IDLE % 0], events=[TOK, b'data: "[DONE]"\n\n'])
        self.assertEqual((rc, runs[0]["status"]), (0, "ok"))

    def test_token_counts_that_are_not_numbers_are_left_out(self):
        for bad in ("2", [2], {"n": 2}, True, -1, float("nan"), float("inf"), 10**400):
            use = {"choices": [], "usage": {"prompt_tokens": bad, "completion_tokens": bad}}
            rc, runs, _ = self.bench([IDLE % 0], words=("10", "20"), events=[TOK, TOK, use])
            self.assertEqual([(r["status"], r["prompt_tokens"], r["completion_tokens"]) for r in runs], [("ok", None, None)] * 2, bad)

    def test_tokens_that_may_be_our_own_are_not_blamed_on_other_clients(self):
        no_usage = [TOK, b"data: [DONE]\n\n"]
        for events, pages, expected in (
                ([TOK], [1000, 1000, 7000], ["error", "deferred"]),                         # cut, so no usage event
                (no_usage, [1000, 1000, 7000], ["contaminated", "deferred"])):              # the server sends none
            rc, runs, _ = self.bench([IDLE % p for p in pages], words=("10", "20"), events=events)
            self.assertEqual([r["status"] for r in runs], expected)
            self.assertEqual(runs[1]["reason"], "6000 prompt tokens since start are not known to be ours: from other clients, "
                                                "or from our own 1 request(s) without a token count")

    def test_other_clients_are_named_when_all_our_own_tokens_are_known(self):
        rc, runs, _ = self.bench([IDLE % 1000, IDLE % 1000, IDLE % 90000])
        self.assertEqual(runs[0]["reason"], "other clients sent 88900 prompt tokens since start")
        no_usage = [TOK, b"data: [DONE]\n\n"]     # a restart gives a new start value, and the count of such requests starts again
        rc, runs, _ = self.bench([IDLE % 9000, IDLE % 9000, IDLE % 9100, IDLE % 10, IDLE % 5010],
                                 words=("10", "20", "30"), events=no_usage)
        self.assertEqual([r["status"] for r in runs], ["ok", "contaminated", "deferred"])
        self.assertIn("our own 1 request(s)", runs[1]["reason"])

    def test_an_output_file_that_cannot_be_written_is_refused_before_anything_is_sent(self):
        """Else every request goes to the shared server, and their results end in a traceback."""
        with tempfile.TemporaryDirectory() as d:
            for path in (os.path.join(d, "no-such-folder", "run.json"), d):
                rc, text, posts = self.run_with_key("", "--out", path)
                self.assertEqual((rc, posts), (2, 0), text)
                self.assertIn("cannot write the output file", text)

    def test_a_pause_that_cannot_be_slept_is_refused_before_anything_is_sent(self):
        """time.sleep refuses it, but only after the first request was sent, and nothing was saved."""
        for value in ("-1", "nan", "inf"):
            rc, text, posts = self.run_with_key("", "--pause", value)
            self.assertEqual((rc, posts), (2, 0), text)
            self.assertIn("--pause must be 0 or more seconds", text)

    def test_ctrl_c_keeps_the_rows_that_were_measured(self):
        """Ctrl+C in the second request: the first row is saved, and the file says that the run was interrupted."""
        real, calls = bg.one_request, []

        def stopped_in_the_second(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(*a, **kw)

        s = Server([IDLE % 0])
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said), \
                mock.patch.object(bg, "one_request", stopped_in_the_second):
            out = os.path.join(d, "o.json")
            try:
                rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics", "--second-look", "0",
                              "--pause", "0", "--out", out, "--words", "10", "20", "30"])
            except KeyboardInterrupt:
                self.fail("Ctrl+C ended the program before the measured rows were saved")
            with open(out, encoding="utf-8") as f:
                saved = json.load(f)
        self.assertEqual((rc, [r["status"] for r in saved["runs"]], saved.get("interrupted")), (130, ["ok"], True), said.getvalue())
        self.assertIn("1 ok, 0 deferred", said.getvalue())

    def interrupted(self, folder, asked, page=IDLE % 0, words=("10", "20", "30")):
        """(exit code, what was printed) of a run with --out run.json in this folder; Ctrl+C comes at request number `asked`,
        or, on a page that shows other requests, in the pause after the first deferral."""
        real, calls = bg.one_request, []

        def one_request(*a, **kw):
            calls.append(1)
            if len(calls) == asked:
                raise KeyboardInterrupt
            return real(*a, **kw)

        s = Server([page])
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said), mock.patch.object(bg, "one_request", one_request), \
                mock.patch.object(bg.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt) if page != IDLE % 0 else time.sleep):
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics", "--second-look", "0", "--settle", "0",
                          "--pause", "0", "--out", os.path.join(folder, "run.json"), "--words", *words])
        return rc, said.getvalue()

    def test_ctrl_c_does_not_write_over_an_earlier_result(self):
        """The same command again, stopped by Ctrl+C: the file of the first run stays as it was, byte for byte."""
        busy = "vllm:num_requests_running 3\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total 0\n"
        for asked, page, kept in ((1, IDLE % 0, None), (1, busy, ["deferred"]), (2, IDLE % 0, ["ok"])):
            with self.subTest(rows_closed=kept), tempfile.TemporaryDirectory() as d:
                self.assertEqual(self.interrupted(d, 0)[0], 0)
                with open(os.path.join(d, "run.json"), "rb") as f:
                    before = f.read()
                rc, said = self.interrupted(d, asked, page)
                with open(os.path.join(d, "run.json"), "rb") as f:
                    self.assertEqual(f.read(), before, "Ctrl+C wrote over the results of an earlier run")
                self.assertEqual(rc, 130, said)
                self.assertIn("run.json is unchanged", said)
                others = sorted(set(os.listdir(d)) - {"run.json"})
                if kept is None:
                    self.assertEqual(others, [])
                    self.assertIn("no row was closed", said)
                    continue
                self.assertEqual(others, ["run.interrupted-1.json"])
                self.interrupted(d, asked, page)            # a third time: the second one's rows stay as well
                self.assertIn("run.interrupted-2.json", os.listdir(d))
                with open(os.path.join(d, "run.interrupted-1.json"), encoding="utf-8") as f:
                    saved = json.load(f)
                self.assertEqual(([r["status"] for r in saved["runs"]], saved["interrupted"]), (kept, True))
                self.assertIn("1 closed row(s) saved", said)

    def test_ctrl_c_says_how_many_rows_it_saved(self):
        for asked, rows in ((1, 0), (3, 2)):
            with tempfile.TemporaryDirectory() as d:
                rc, said = self.interrupted(d, asked)
                with open(os.path.join(d, "run.json"), encoding="utf-8") as f:
                    saved = json.load(f)
                self.assertEqual((rc, len(saved["runs"]), saved["interrupted"]), (130, rows, True))
                self.assertIn("%d closed row(s) saved" % rows if rows else "no row was closed", said)


class Cycle2(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bg.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def snapshots(self, *pages):
        """Take one counters snapshot per page, a second apart, and report them."""
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        f = os.path.join(t.name, "c.jsonl")
        s = Server(list(pages))
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        codes = []
        for i, _ in enumerate(pages):
            with mock.patch.object(bg.time, "time", return_value=1000.0 + 10 * i):
                codes.append(self.run_cli(["counters", "--metrics-url", s.url + "/metrics", "--out", f])[0])
        rows = []
        if os.path.exists(f):
            with open(f, encoding="utf-8") as h:
                rows = [json.loads(x) for x in h]
        return codes, rows, self.run_cli(["counters", "--report", f])[1] if rows else ""

    def test_llama_cpp_counters_are_recorded_and_reported(self):
        page = "llamacpp:prompt_tokens_total %d\nllamacpp:tokens_predicted_total %d\n"
        codes, rows, report = self.snapshots(page % (100, 50), page % (300, 550))
        self.assertEqual(codes, [0, 0])
        self.assertEqual(rows[0]["v"].get("llamacpp:tokens_predicted_total"), 50)
        self.assertIn("gen_tok/s=50.00 prompt_tok/s=20.0 req/h=not measured mean_ttft_s=not measured", report)

    def test_a_page_with_no_known_counter_records_nothing_and_fails(self):
        for page in ("sglang:tokens_total 5\n", "vllm:generation_tokens_total NaN\n", "", None):
            codes, rows, _ = self.snapshots(page)
            self.assertEqual((codes, rows), ([1], []), page)

    def test_a_missing_counter_is_not_measured_not_zero(self):
        codes, rows, report = self.snapshots("vllm:generation_tokens_total 10\n", "vllm:generation_tokens_total 110\n")
        self.assertIn("gen_tok/s=10.00 prompt_tok/s=not measured req/h=not measured", report)
        codes, rows, report = self.snapshots("vllm:generation_tokens_total 10\n", "llamacpp:tokens_predicted_total 110\n")
        self.assertIn("gen_tok/s=not measured", report)

    def test_empty_snapshots_from_older_versions_are_not_measured(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "c.jsonl")
            with open(f, "w", encoding="utf-8") as h:
                for i in range(2):
                    h.write(json.dumps({"ts": "t%d" % i, "epoch": i * 10, "v": {}}) + "\n")
            report = self.run_cli(["counters", "--report", f])[1]
        self.assertNotIn("0.0", report)
        self.assertEqual(report.count("not measured"), 4)

    def test_summarize_keeps_the_gated_flag_and_version(self):
        row = {"target_words": 10, "utc": "u", "status": "ok"}
        with tempfile.TemporaryDirectory() as d:
            files = []
            for i, extra in enumerate(({"gated": True, "benchgate_version": "9"}, {"gated": False}, {})):
                files.append(os.path.join(d, "%d.json" % i))
                with open(files[-1], "w", encoding="utf-8") as f:
                    json.dump(dict({"model": "m", "runs": [row]}, **extra), f)
            lines = self.run_cli(["summarize"] + files)[1].splitlines()
        self.assertTrue(lines[0].endswith(",utc,gated,benchgate_version"), lines[0])
        self.assertEqual([x.split(",")[-2:] for x in lines[1:]], [["true", "9"], ["false", "unknown"], ["unknown", "unknown"]])

    def test_summarize_prints_only_results(self):
        runs = [{"target_words": i, "utc": "u", "status": s} for i, s in enumerate(("deferred", "ok", "contaminated", "error"))]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"model": "m", "gated": True, "runs": runs}, f)
            lines = self.run_cli(["summarize", p])[1].splitlines()
        self.assertEqual([x.split(",")[1] for x in lines], ["target_words", "1"])

    def test_changed_rules_do_not_carry_the_released_version(self):
        self.assertEqual(bg.__version__, "0.3.0.dev0")
        with open(os.path.join(os.path.dirname(bg.__file__), "pyproject.toml"), encoding="utf-8") as f:
            self.assertIn('version = "%s"' % bg.__version__, f.read())


class Cycle8(unittest.TestCase):
    """A snapshot file is appended to by a scheduler: one cut-off line must not cost the history."""

    ROW = '{"ts": "t%d", "epoch": %d, "v": {"vllm:generation_tokens_total": %d}}\n'

    def report(self, path):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bg.main(["counters", "--report", path])
        return rc, out.getvalue(), err.getvalue()

    def file(self, text):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "c.jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def test_a_cut_off_line_is_named_and_the_rest_is_reported(self):
        path = self.file(self.ROW % (1, 100, 10) + '{"ts": "t2", "ep\n' + self.ROW % (3, 110, 60))
        rc, out, err = self.report(path)
        self.assertEqual(rc, 1, err)                       # something was not read: not a clean run
        self.assertIn("line 2: unreadable", err)
        self.assertIn("gen_tok/s=5.00", out)

    def test_a_snapshot_after_a_cut_off_line_starts_on_its_own_line(self):
        path = self.file('{"ts": "t1", "ep')
        with mock.patch.object(bg, "fetch_metrics", return_value={"vllm:generation_tokens_total": 1.0}):
            self.assertEqual(bg.main(["counters", "--metrics-url", "http://x/metrics", "--out", path]), 0)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.loads(f.read().splitlines()[-1])["v"], {"vllm:generation_tokens_total": 1.0})

    def test_a_missing_snapshot_file_is_a_message(self):
        rc, _, err = self.report(os.path.join(tempfile.gettempdir(), "benchgate-no-such-dir", "c.jsonl"))
        self.assertEqual(rc, 2)
        self.assertIn("cannot read the snapshot file", err)


if __name__ == "__main__":
    unittest.main()
