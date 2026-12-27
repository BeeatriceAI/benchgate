"""Attacks from the independent review of 2026-12-27: somebody is on the server, and the metrics page hides it. The server
here knows whether a user is active, and counts every request that reaches it meanwhile."""
import contextlib, io, json, os, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import benchgate as bg

V = "vllm:num_requests_running %s\nvllm:num_requests_waiting 0\nvllm:prompt_tokens_total %s\n"
QUICK = ["--second-look", "0"] if hasattr(bg, "look_again") else []         # tools/revert_check.py --history runs older code too


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *a):
        pass


class Server:
    """metrics(handler, server) writes the page."""
    def __init__(self, metrics, usage, status=200, events=None):
        self.posts = self.posts_while_user = self.gets = 0
        self.user, self.tokens = True, 1000
        o = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                o.gets += 1
                metrics(self, o)

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                o.posts += 1
                o.posts_while_user += o.user
                o.tokens += usage["prompt_tokens"]
                self.send_response(status)
                self.end_headers()
                for d in events or ({"choices": [{"delta": {"content": "a"}}]}, {"choices": [{"delta": {"content": "b"}}]}, {"choices": [], "usage": usage}):
                    self.wfile.write(("data: %s\n\n" % json.dumps(d)).encode())
                if events is None:
                    self.wfile.write(b"data: [DONE]\n\n")

        self.srv = Quiet(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, args=(0.05,), daemon=True).start()


def reply(h, text, code=200, length=0, **headers):
    data = text.encode()
    h.send_response(code)
    for k, v in headers.items():
        h.send_header(k, v)
    if length is not None:
        h.send_header("Content-Length", str(length or len(data)))
    h.end_headers()
    h.wfile.write(data)


def page(text, **kw):
    return lambda h, o: reply(h, text % {"tokens": o.tokens}, **kw)


IDLE = V % (0, "%(tokens)d")


class Review(unittest.TestCase):
    def bench(self, metrics, *extra, words=("10",), user=True, usage=None, **kw):
        s = Server(metrics, usage or {"prompt_tokens": 100, "completion_tokens": 2}, **kw)
        s.user = user
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            out = os.path.join(d, "o.json")
            rc = bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics", "--pause", "0",
                          "--settle", "0.2", "--out", out, *QUICK, *extra, "--words", *words])
            with open(out, encoding="utf-8") as f:
                return rc, json.load(f)["runs"], s

    def held(self, metrics, *extra, what=None):
        rc, runs, s = self.bench(metrics, *extra)
        self.assertEqual((rc, runs[0]["status"], s.posts_while_user), (1, "deferred", 0), what)
        return runs[0]["reason"]

    def test_an_idle_server_is_measured(self):
        rc, runs, s = self.bench(page(IDLE), user=False, words=("10", "20", "30"))
        self.assertEqual((rc, [r["status"] for r in runs]), (0, ["ok"] * 3))

    # 1. gauges that follow the work with a delay

    def test_a_user_who_shows_only_in_the_second_look_is_seen(self):
        def late(h, o):         # reads 1 and 2 are the start page and the first look
            reply(h, V % (0 if o.gets < 3 else 1, o.tokens))
        self.assertEqual(self.held(late), "1 request(s) running or waiting")

    def test_tokens_counted_between_the_two_looks_are_somebody_elses(self):
        self.assertIn("between the two looks", self.held(lambda h, o: reply(h, V % (0, o.tokens + (o.gets > 2)))))

    def test_the_second_look_comes_after_the_wait(self):
        with mock.patch.object(bg.time, "sleep") as sleep:
            self.bench(page(IDLE), "--second-look", "7", user=False)
            self.assertIn(mock.call(7.0), sleep.call_args_list)
        for bad in ("-1", "nan", "inf"):
            with self.subTest(bad), self.assertRaises(FileNotFoundError):       # refused: no output file
                self.bench(page(IDLE), "--second-look", bad)

    # 2. a page that does not change

    def test_a_frozen_page_is_noticed_after_one_request_and_ends_the_run(self):
        rc, runs, s = self.bench(page(V % (0, 1000)), words=("10", "20", "30", "40"))
        self.assertEqual((rc, [r["status"] for r in runs], s.posts), (1, ["contaminated"], 1))
        self.assertIn("did not grow", runs[0]["reason"])

    def test_a_named_counter_that_never_moves_is_noticed(self):
        rc, runs, s = self.bench(page(IDLE + "vllm:kv_cache_usage_perc 0\n"), "--prompt-tokens-metric", "vllm:kv_cache_usage_perc")
        self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"))

    def test_a_counter_that_grows_a_moment_later_or_leaves_out_cached_tokens_is_fine(self):
        def lag(h, o):
            o.after = getattr(o, "after", 0) + bool(o.posts)
            reply(h, V % (0, o.tokens if o.after != 1 else 1000))
        self.assertEqual(self.bench(lag, user=False)[1][0]["status"], "ok")
        few = lambda h, o: reply(h, V % (0, 1000 + 3 * o.posts))                       # llama.cpp: 97 of 100 came from its cache
        self.assertEqual(self.bench(few, user=False)[1][0]["status"], "ok")
        usage = {"prompt_tokens": 100, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 100}}
        self.assertEqual(self.bench(page(V % (0, 1000)), user=False, usage=usage)[1][0]["status"], "ok")

    def test_a_failed_answer_does_not_let_a_frozen_page_pass(self):
        no_end = [{"choices": [{"delta": {"content": "a"}}]}]
        for what, kw in (("503", dict(status=503)), ("no sign of the end", dict(events=no_end))):
            rc, runs, s = self.bench(page(V % (0, 1000)), words=("10",) * 6, **kw)
            self.assertEqual((rc, [r["status"] for r in runs], s.posts), (1, ["error"], 1), what)
        rc, runs, s = self.bench(page(IDLE), user=False, words=("10",) * 3, events=no_end)
        self.assertEqual([r["status"] for r in runs], ["error"] * 3)                     # the page moves: go on

    def six_digits(self, base, tokens, count=6):
        """llama.cpp writes its counter as C++ does by default, with six digits: 2.34568e+08."""
        return self.bench(lambda h, o: reply(h, V % (0, "%g" % (base + o.tokens - 1000))), user=False, words=("10",) * count,
                          usage={"prompt_tokens": tokens, "completion_tokens": 2})

    def test_a_counter_shown_in_steps_is_not_taken_for_a_frozen_one(self):
        rc, runs, s = self.six_digits(234567890, 300)
        states = [r["status"] for r in runs]
        self.assertEqual((s.posts, set(states)), (6, {"ok", "unverified"}), states)
        self.assertIn("in steps of 1000", next(r["reason"] for r in runs if r["status"] == "unverified"))
        for base, tokens in ((5000123, 30), (34567890, 60), (34567890, 300)):
            rc, runs, s = self.six_digits(base, tokens)
            self.assertEqual((rc, s.posts, {r["status"] for r in runs} - {"ok", "unverified"}), (0, 6, set()), (base, tokens))

    def test_a_frozen_counter_in_steps_ends_the_run_when_our_tokens_must_show(self):
        rc, runs, s = self.bench(page(V % (0, "2.34568e+08")), words=("10",) * 9, usage={"prompt_tokens": 300, "completion_tokens": 2})
        self.assertEqual((rc, [r["status"] for r in runs]), (1, ["unverified"] * 3 + ["contaminated"]))
        rc, runs, s = self.bench(page(V % (0, 234567890)), words=("10",) * 9)            # all digits are there: no steps
        self.assertEqual((rc, [r["status"] for r in runs]), (1, ["contaminated"]))

    def test_tokens_that_can_be_a_step_of_the_counter_are_not_blamed_on_others(self):
        rc, runs, s = self.six_digits(1234567890, 2500)
        self.assertIn("in steps of 10000", next(r["reason"] for r in runs if r["status"] == "contaminated"))
        self.assertNotIn("other clients sent", json.dumps(runs))

    def restart(self, read, gap=False):
        """Rows of six requests; the engine restarts before this read of the page, and from then on others send 100,000
        tokens with each request of ours. gap: the first page after it has no counter yet."""
        reads = posts = 0
        def fetch(url, *a, **kw):
            nonlocal reads
            reads += 1
            text = V % (0, 5000000 + 100 * posts if reads < read else 10 + 100100 * posts)
            return (text.replace("vllm:prompt_tokens_total", "x") if gap and reads == read else text).encode()
        def ask(*a, **kw):
            nonlocal posts
            posts += 1
            return {"prompt_tokens": 100, "completion_tokens": 2, "cached_tokens": 0}
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(bg, "fetch_page", fetch), mock.patch.object(bg, "one_request", ask), mock.patch.object(bg.time, "sleep"):
            out = os.path.join(d, "o.json")
            bg.main(["run", "--base", "http://x/v1", "--model", "m", "--metrics-url", "http://x/m", "--pause", "0", "--settle", "0",
                     "--out", out, "--words"] + ["1"] * 6)
            with open(out, encoding="utf-8") as f:
                return " ".join(r["status"] for r in json.load(f)["runs"])

    def test_a_restart_at_any_read_does_not_switch_the_token_check_off(self):
        for read in range(2, 14):
            self.assertRegex(self.restart(read), r"\A(ok ?)*((contaminated|deferred) ?)+\Z", read)

    def test_a_restart_with_a_page_that_has_no_counter_yet(self):
        for read in range(2, 14):
            self.assertRegex(self.restart(read, gap=True), r"\A(ok ?)*((contaminated|deferred) ?)+\Z", read)

    def test_a_page_that_says_it_comes_from_a_cache_is_refused(self):
        self.assertIn("cache", self.held(page(IDLE, Age="86400")))

    # 3. how the page arrives

    def test_only_code_200_is_read(self):
        for code in (206, 203):
            self.assertIn("HTTP %d" % code, self.held(page(IDLE, code=code), what=code))

    def test_a_page_that_was_cut_short_is_refused(self):
        cut = V.replace("prompt", "x_prompt") % (0, 5) + "vllm:prompt_tokens_total 5\n"
        for name, kw in (("shorter than its length", dict(length=5000)), ("no length given", dict(length=None))):
            self.held(page(cut, **kw), what=name)
        self.held(page("%x\r\n%s\r\n" % (len(cut), cut), length=None, **{"Transfer-Encoding": "chunked"}), what="no last chunk")
        self.held(page(cut + "# the rest, with the busy engine, was cut he"))

    def test_a_page_that_never_ends_is_given_up(self):
        def body(h, o):
            h.send_response(200)
            h.send_header("Content-Length", "1000000")
            h.end_headers()
            for _ in range(60):
                h.wfile.write(b"# x\n")
                time.sleep(0.05)
        def header(h, o):
            for _ in range(60):
                h.wfile.write(b"H")
                time.sleep(0.05)
        for drip in (body, header):
            with mock.patch.object(bg, "PAGE_SECONDS", 0.4, create=True):
                begin = time.perf_counter()
                self.held(drip)
                self.assertLess(time.perf_counter() - begin, 2)

    def test_a_page_that_is_too_large_is_refused(self):
        with mock.patch.object(bg, "PAGE_BYTES", 1000, create=True):
            self.held(page(IDLE + "# x\n" * 1000))

    def test_an_old_sample_does_not_count(self):
        for age in (21600, 120, -21600):
            stamp = " %d\n" % ((time.time() - age) * 1000)
            self.held(page(IDLE.replace("\n", stamp)), what=age)
        fresh = lambda h, o: reply(h, (V % (0, o.tokens)).replace("\n", " %d\n" % (time.time() * 1000)))
        self.assertEqual(self.bench(fresh, user=False)[1][0]["status"], "ok")

    # 6. other names

    def test_requests_under_other_names_are_seen(self):
        for line in ("engine_numRequestsRunning 2", "NUM_REQUESTS_RUNNING 2", "ray_serve_num_ongoing_requests_at_replicas 2",
                     "engine_running_request_count 2", "tgi_batch_current_size 2", "tgi_queue_size 5", "x_num_running_sequences 2",
                     "x_num_requests_executing 2", "x_num_requests_preempted 2", "x_scheduled_requests 2", "x_slots_busy 2",
                     "dynamo_frontend_inflight_requests 2", '{"vllm:num_requests_running",engine="1"} 3', '{"x.requests.running"} 3'):
            self.held(page(IDLE + line + "\n"), what=line)

    def test_sums_averages_and_settings_are_no_sign_of_a_user(self):
        lines = ("vllm:request_queue_time_seconds_bucket{le=\"1\"} 4", "vllm:request_queue_time_seconds_count 4", "vllm:request_queue_time_seconds_sum 1",
                 "llamacpp:n_busy_slots_per_decode 1.25", "sglang:max_running_requests_under_SLO 64", "x_requests_waiting_total 7")
        self.assertEqual(self.bench(page(IDLE + "\n".join(lines) + "\n"), user=False)[0], 0)

    def test_an_engine_named_without_its_queue_is_refused_while_the_queue_is_not_empty(self):
        for run, queue, tokens in (("tgi_batch_current_size", "tgi_queue_size", "tgi_request_input_length_sum"),
                                   ("sglang:num_running_reqs", "sglang:num_queue_reqs", "sglang:prompt_tokens_total")):
            with self.subTest(run):
                reason = self.held(page("%s 0\n%s 5\n%s 5\n" % (run, queue, tokens)), "--running-metric", run, "--prompt-tokens-metric", tokens)
                self.assertIn(queue + " is 5", reason)

    def test_a_very_long_name_takes_no_time(self):
        begin = time.perf_counter()
        bg.unknown_requests({"a" * 60000: 1.0}, ((), ()), bg.BUILT_IN)
        self.assertLess(time.perf_counter() - begin, 0.5)


if __name__ == "__main__":
    unittest.main()
