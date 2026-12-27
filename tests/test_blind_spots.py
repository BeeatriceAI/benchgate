"""Metrics pages on which somebody is using the server although the numbers benchgate first looks at say 0, or on
which it cannot tell. Every one must be refused unless the operator names the metric. The pages in tests/pages/ are
written after the source of each engine; none was recorded from a running server."""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_regressions as tr
bg = tr.bg
SGLANG = ("--running-metric", "sglang:num_running_reqs", "--waiting-metric", "sglang:num_queue_reqs",
          "--prompt-tokens-metric", "sglang:prompt_tokens_total")
TGI = ("--running-metric", "tgi_batch_current_size", "--waiting-metric", "tgi_queue_size",
       "--prompt-tokens-metric", "tgi_request_input_length_sum")
ENGINES = {"vllm-0.36.0": (), "vllm-0.6.0": (), "llama.cpp-1.2.0": (), "sglang-1.0.1": SGLANG, "tgi-3.3.7": TGI}


def page(name, *changes):
    """The page, with the value of each named line changed (or the line taken out for None)."""
    with open(os.path.join(HERE, "pages", name + ".txt"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    for start, value in changes:
        hit = [i for i, x in enumerate(lines) if x.startswith(start)]
        assert hit, (name, start)
        lines[hit[-1]] = "" if value is None else lines[hit[-1]].rsplit(" ", 1)[0] + " " + value
    return "\n".join(lines) + "\n"


class Blind(unittest.TestCase):
    bench = tr.T.bench

    def refused(self, text, *extra):
        """The reason why nothing was sent."""
        rc, runs, s = self.bench([text], *extra)
        self.assertEqual((rc, runs[0]["status"], s.posts), (1, "deferred", 0), text)
        return runs[0]["reason"]

    def sent(self, text, *extra):
        rc, runs, s = self.bench([text], *extra)
        self.assertEqual((rc, runs[0]["status"], s.posts), (0, "ok", 1), runs[0].get("reason"))

    def cli(self, *extra, metrics=True):
        """(exit code, what was printed, requests sent, pages read) of a run that may refuse its options."""
        s = tr.Server([page("vllm-0.36.0")])
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            argv = ["run", "--base", s.url + "/v1", "--model", "m", "--words", "10", "--pause", "0", "--out", os.path.join(d, "o.json")]
            rc = bg.main(argv + (["--metrics-url", s.url + "/metrics"] if metrics else []) + list(extra))
        return rc, said.getvalue(), s.posts

    # which engine is known, and which has to be named

    def test_an_idle_page_of_each_engine_is_accepted(self):
        for name, named in ENGINES.items():
            with self.subTest(name):
                self.sent(page(name), *named)

    def test_an_engine_that_is_not_built_in_is_refused_until_its_metrics_are_named(self):
        for name in ("sglang-1.0.1", "tgi-3.3.7"):
            with self.subTest(name):
                self.assertIn("--running-metric", self.refused(page(name)))

    def test_a_busy_page_of_each_engine_is_refused(self):
        busy = {"vllm-0.36.0": ["vllm:num_requests_running", "vllm:num_requests_waiting{"], "vllm-0.6.0": ["vllm:num_requests_running"],
                "llama.cpp-1.2.0": ["llamacpp:requests_processing", "llamacpp:requests_deferred"],
                "sglang-1.0.1": ["sglang:num_running_reqs", "sglang:num_queue_reqs"], "tgi-3.3.7": ["tgi_batch_current_size", "tgi_queue_size"]}
        for name, lines in busy.items():
            for line in lines:
                with self.subTest(name, line=line):
                    self.assertEqual(self.refused(page(name, (line, "1")), *ENGINES[name]), "1 request(s) running or waiting")

    def test_a_renamed_running_or_waiting_metric_is_refused(self):
        for old in ("num_requests_running", "num_requests_waiting"):
            self.refused(page("vllm-0.36.0").replace("vllm:" + old, "vllm:v2_" + old))
        for old in ("requests_processing", "requests_deferred"):
            self.refused(page("llama.cpp-1.2.0").replace("llamacpp:" + old, "llamacpp:v2_" + old))

    def test_a_named_metric_that_is_not_on_the_page_is_refused(self):
        for i in (1, 3):
            named = list(SGLANG)
            named[i] = "sglang:gone"
            self.assertIn("sglang:gone", self.refused(page("sglang-1.0.1"), *named))

    # pages that looked idle

    def test_a_page_without_the_prompt_token_counter_is_refused(self):
        """Without it a request of somebody else that falls between two checks is never noticed."""
        for name, line in (("vllm-0.6.0", "vllm:prompt_tokens_total"), ("llama.cpp-1.2.0", "llamacpp:prompt_tokens_total")):
            with self.subTest(name):
                text = page(name, (line, None))
                self.assertIn("no prompt token counter (%s)" % line, self.refused(text))
                self.sent(text, "--no-prompt-tokens-metric")
        renamed = page("vllm-0.6.0").replace("vllm:prompt_tokens_total", "vllm:prompt_tokens_v2_total")
        self.refused(renamed)
        self.sent(renamed, "--prompt-tokens-metric", "vllm:prompt_tokens_v2_total")

    def test_a_token_counter_that_appears_later_gives_a_new_start_value(self):
        """Some engines publish a counter only after the first request; its first value is not somebody's growth."""
        late = page("vllm-0.6.0", ("vllm:prompt_tokens_total", None))
        rc, runs, s = self.bench([late, late, page("vllm-0.6.0", ("vllm:prompt_tokens_total", "90000"))], words=("10", "20"))
        self.assertEqual([r["status"] for r in runs], ["deferred", "ok"])
        rc, runs, s = self.bench([late, late, tr.IDLE % 90000, tr.IDLE % 90100, tr.IDLE % 99000], words=("10", "20", "30"))
        self.assertEqual([r["status"] for r in runs], ["deferred", "ok", "deferred"])

    def other_state(self, name, line, *named):
        busy = page(name, (line, "2"))
        self.assertIn(line + " is 2", self.refused(busy, *named))
        self.sent(busy, "--ignore-metric", line, *named)
        rc, runs, s = self.bench([page(name), page(name), busy], "--settle", "0.2", *named)
        self.assertEqual((rc, runs[0]["status"]), (1, "contaminated"))
        self.assertIn(line + " is 2", runs[0]["reason"])

    def test_requests_in_a_state_without_a_name_of_its_own_are_seen(self):
        """vLLM up to 0.9.0 can swap a running request out: it is then neither running nor waiting."""
        self.other_state("vllm-0.6.0", "vllm:num_requests_swapped")

    def test_requests_in_another_state_of_a_named_engine_are_seen(self):
        self.other_state("sglang-1.0.1", "sglang:num_grammar_queue_reqs", *SGLANG)

    def test_two_engines_on_one_page_are_refused_until_one_is_named(self):
        named = ("--running-metric", "vllm:num_requests_running", "--waiting-metric", "vllm:num_requests_waiting",
                 "--prompt-tokens-metric", "vllm:prompt_tokens_total")
        for processing in ("0", "3"):
            both = page("vllm-0.36.0") + page("llama.cpp-1.2.0", ("llamacpp:requests_processing", processing))
            self.assertIn("more than one engine (vllm, llama.cpp)", self.refused(both))
        self.assertIn("llamacpp:requests_processing is 3", self.refused(both, *named))      # same machine, still in use
        self.sent(page("vllm-0.36.0") + page("llama.cpp-1.2.0"), *named)

    def test_a_label_set_that_cannot_be_read_does_not_count_as_zero(self):
        """Two label sets, one per engine process: the busy one must not vanish from the sum."""
        for line in ('vllm:num_requests_running{engine="1"}', 'vllm:num_requests_running{engine="1"} n/a', 'vllm:num_requests_running{engine="1 3'):
            with self.subTest(line):
                self.assertIn("not finite", self.refused(page("vllm-0.36.0") + line + "\n"))

    def test_a_negative_label_set_does_not_cancel_a_busy_one(self):
        text = page("vllm-0.36.0") + 'vllm:num_requests_running{engine="2"} 1\nvllm:num_requests_running{engine="3"} -1\n'
        self.assertIn("not finite", self.refused(text))
        self.refused(tr.IDLE.replace("running 0", "running -1") % 5)

    # pages that cannot be read, with the reason

    def test_an_answer_that_refuses_says_which_code(self):
        for code, hint in ((401, "--key-for-metrics"), (403, "--key-for-metrics"), (404, ""), (501, "--metrics")):
            with self.subTest(code):
                reason = self.refused(code)
                self.assertTrue(reason.startswith("metrics unreadable (fail closed): HTTP %d" % code), reason)
                self.assertIn(hint, reason)

    def test_a_login_page_with_code_200_is_refused(self):
        self.refused("<html>\n<title>Sign in</title>\nbody { margin: 0 }\nrunning 0\nwaiting 0\n</html>\n")

    def test_the_key_goes_to_the_metrics_page_only_when_asked(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "key.txt")
            with open(path, "w") as f:
                f.write("example-key-123")
            rc, runs, s = self.bench([page("llama.cpp-1.2.0")], "--key-file", path)
            self.assertEqual(set(s.page_keys), {None})
            rc, runs, s = self.bench([page("llama.cpp-1.2.0")], "--key-file", path, "--key-for-metrics")
            self.assertEqual((rc, set(s.page_keys)), (0, {"Bearer example-key-123"}))

    # options that would weaken the gate without anybody noticing

    def test_a_name_that_cannot_show_an_idle_server_is_refused(self):
        """A counter of finished requests is 0 while the first request runs; an empty value is an unset shell variable."""
        for name in ("tgi_request_count", "sglang:num_requests_total", "x_sum", "x_bucket", "", " ", "two words"):
            for flag in ("--running-metric", "--waiting-metric"):
                with self.subTest(flag, name=name):
                    extra = [flag, name, "--no-prompt-tokens-metric"] + (["--running-metric", "ok_name"] if flag == "--waiting-metric" else [])
                    rc, said, posts = self.cli(*extra)
                    self.assertEqual((rc, posts), (2, 0), said)
                    self.assertIn(flag, said)

    def test_half_a_set_of_names_is_refused(self):
        for extra in (["--waiting-metric", "a"], ["--running-metric", "a"], ["--prompt-tokens-metric", "a", "--no-prompt-tokens-metric"],
                      ["--prompt-tokens-metric", ""], ["--ignore-metric", ""], ["--ignore-metric", "vllm:num_requests_running"]):
            with self.subTest(extra):
                rc, said, posts = self.cli(*extra)
                self.assertEqual((rc, posts), (2, 0), said)

    def test_names_without_a_metrics_page_are_refused(self):
        rc, said, posts = self.cli(*SGLANG, metrics=False)
        self.assertEqual((rc, posts), (2, 0), said)
        self.assertIn("--metrics-url", said)

    def test_the_output_names_what_the_operator_chose(self):
        s = tr.Server([page("tgi-3.3.7")])
        self.addCleanup(s.srv.server_close)
        self.addCleanup(s.srv.shutdown)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            out = os.path.join(d, "o.json")
            bg.main(["run", "--base", s.url + "/v1", "--model", "m", "--metrics-url", s.url + "/metrics", "--words", "10", "--pause", "0",
                     "--out", out, "--running-metric", "tgi_batch_current_size", "--no-prompt-tokens-metric", "--ignore-metric", "x"])
            with open(out, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["named_metrics"], {"running": ["tgi_batch_current_size"], "waiting": [],
                                                                 "prompt_tokens": "not checked", "ignored": ["x"]})

    # the run itself

    def test_a_deferred_row_waits_before_the_next_check(self):
        """Without the pause every repeat was used up in an instant, and the metrics page was asked in a tight loop."""
        with mock.patch.object(bg.time, "sleep") as sleep:
            rc, runs, s = self.bench([tr.IDLE.replace("running 0", "running 2") % 5], "--pause", "7", words=("10", "20", "30"))
        self.assertEqual([r["status"] for r in runs], ["deferred"] * 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list if c.args[0] == 7], [7, 7, 7])


if __name__ == "__main__":
    unittest.main()
