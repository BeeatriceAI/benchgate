"""The trace tool, run against examples/fake_server.py. This shows that the tool records and checks; it is no result
from a real server, and the tool has to say so itself."""
import contextlib, hashlib, io, json, os, subprocess, sys, tempfile, threading, unittest
from http.server import ThreadingHTTPServer
from unittest import mock
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path[:0] = [os.path.join(ROOT, "tools"), os.path.join(ROOT, "examples")]
import fake_server
import live_trace as lt


class Quiet(ThreadingHTTPServer):
    daemon_threads = True


class Capture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """One capture for all tests that only read it. 3 is the exit code for: shown, but synthetic."""
        cls.dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        cls.code, cls.said, cls.trace, cls.run_file = cls.capture(cls.dir.name)
        with open(cls.trace, encoding="utf-8") as f:
            cls.events = [json.loads(x) for x in f]

    @staticmethod
    def capture(folder, *extra, busy=False, handler=fake_server.H):
        fake_server.BUSY = busy
        srv = Quiet(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d" % srv.server_address[1]
        trace, out = os.path.join(folder, "t.jsonl"), os.path.join(folder, "run.json")
        try:
            with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
                code = lt.main(["capture", "--trace", trace, "--server", "fake server of this repository", "--base", url + "/v1",
                                "--model", "m", "--metrics-url", url + "/metrics", "--pause", "0.2", "--second-look", "0.1", "--out", out] + list(extra))
        finally:
            srv.shutdown()
            srv.server_close()
            fake_server.BUSY = False
        return code, said.getvalue(), trace, out

    def check(self, path, *extra):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = lt.main(["check", path] + list(extra))
        return code, said.getvalue()

    def changed(self, change, rechain=False):
        """check() of a copy of the trace after change(events); rechain makes the hashes fit again, as a forger would."""
        events = json.loads(json.dumps(self.events))
        events = change(events) or events
        lines, prev = [], "0" * 64
        for e in events:
            if rechain:
                e["prev"] = prev
            lines.append(json.dumps(e, sort_keys=True))
            prev = hashlib.sha256(lines[-1].encode()).hexdigest()
        path = os.path.join(self.dir.name, "changed.jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        return self.check(path)

    def first(self, events, kind, **having):
        return next(e for e in events if e["event"] == kind and all(e.get(k) == v for k, v in having.items()))

    def test_the_capture_shows_deferral_and_resume_and_says_it_is_synthetic(self):
        self.assertEqual(self.code, 3, self.said)
        with open(self.run_file, encoding="utf-8") as f:
            states = " ".join(r["status"] for r in json.load(f)["runs"])
        self.assertRegex(states, r"\Aok( deferred)+( ok){1,2}\Z")
        code, said = self.check(self.trace, "--run", self.run_file)
        self.assertEqual(code, 3, said)
        self.assertIn("SYNTHETIC", said)
        self.assertIn("DEFERRAL AND RESUME: shown", said)
        code, said = self.changed(lambda ev: [e["values"].pop(lt.FAKE, 0) for e in ev if e["event"] == "metrics"] and None, True)
        self.assertEqual(code, 0)                       # a mark can be taken out: the text must say what that means
        self.assertIn("cannot prove that the server was real", said)

    def test_the_command_line_does_not_exit_0_for_a_synthetic_trace(self):
        p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "live_trace.py"), "check", self.trace], stdout=subprocess.PIPE)
        self.assertEqual(p.returncode, 3)

    def test_a_weakened_gate_is_said(self):
        self.assertIn("gate settings: WEAKENED or changed: second look 0.1 s after the first, not 1\n", self.said)
        start = json.loads(json.dumps(self.events[0]))
        self.assertEqual(lt.settings(dict(start, second_look=1.0)), "gate settings: as built in")
        with tempfile.TemporaryDirectory() as d:
            code, said, trace, _ = self.capture(d, "--running-metric", "vllm:num_requests_running", "--no-prompt-tokens-metric", "--ignore-metric",
                                                "x_requests_running", "--max-foreign-prompt-tokens", "1e12", "--settle", "60")
            said = self.check(trace)[1]
        for text in ("WEAKENED", "vllm:num_requests_running", "no check of the prompt token counter", "x_requests_running", "1e+12", "settle 60", "second look 0.1"):
            self.assertIn(text, said)

    def test_two_other_gauges_in_any_order_are_no_problem(self):
        more = b"vllm:num_requests_swapped 1\nvllm:num_requests_paused 1\n"
        class Two(fake_server.H):
            def do_GET(self):
                real = self.wfile.write
                self.wfile = mock.Mock(write=lambda b: real(b + more), flush=lambda: None, closed=False)
                super().do_GET()
            def send_header(self, key, value):
                super().send_header(key, str(int(value) + len(more)) if key == "Content-Length" else value)
        with tempfile.TemporaryDirectory() as d:
            code, said, trace, _ = self.capture(d, "--checks", "2", handler=Two)
        self.assertIn("vllm:num_requests_paused is 1, vllm:num_requests_swapped is 1", said)
        self.assertNotIn("PROBLEM", said)

    def test_one_file_for_trace_and_output_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("t.jsonl", os.path.join(".", "t.jsonl")):
                code, said, trace, _ = self.capture(d, "--out", os.path.join(d, name))
                self.assertEqual((code, os.path.exists(trace)), (2, False), said)

    def test_a_row_that_contradicts_its_decision_is_noticed(self):
        def after(ev):                                  # the check after the request found other clients, the row says ok
            e = self.first(ev, "after")
            ev[ev.index(e) - 1]["values"]["vllm:prompt_tokens_total"] = 1e6
            e["reason"] = "other clients sent 998900 prompt tokens since start"
        def deferred(ev):
            self.first(ev, "row", status="deferred")["status"] = "ok"
        def failed(ev):
            self.first(ev, "answer")["error"] = "OSError"
        for change in (after, deferred, failed):
            with self.subTest(change.__name__):
                code, said = self.changed(change, rechain=True)
                self.assertEqual(code, 1)
                self.assertRegex(said, "the row says ok, the decisions say (contaminated|deferred|error)")

    def test_every_check_and_every_request_is_in_the_trace_in_order(self):
        kinds = [e["event"] for e in self.events]
        self.assertEqual((kinds[0], kinds[-1]), ("capture_start", "capture_end"))
        with open(self.run_file, encoding="utf-8") as f:
            runs = json.load(f)["runs"]
        self.assertEqual([(e["row"], e["status"]) for e in self.events if e["event"] == "row"], [(i, r["status"]) for i, r in enumerate(runs)])
        self.assertEqual(kinds.count("gate"), len(runs))
        self.assertEqual(kinds.count("send"), sum(r["status"] != "deferred" for r in runs))
        self.assertEqual([e["t"] for e in self.events], sorted(e["t"] for e in self.events))
        times = self.first(self.events, "answer")["times"]
        self.assertTrue(times["sent"] <= times["first"] <= times["end"], times)

    def test_no_text_address_or_key_is_in_the_trace(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, BENCHGATE_KEY="example-key-123"):
            code, said, trace, _ = self.capture(d, "--model", "/srv/private/folder/model.gguf")
            with open(trace, encoding="utf-8") as f:
                text = f.read()
        self.assertEqual(code, 3, said)
        for private in ("127.0.0.1", "http", "example-key-123", "alfa bravo", "tok ", "/srv/private", "folder"):
            self.assertNotIn(private, text)
        self.assertIn('"model.gguf"', text)

    def test_a_busy_server_gets_no_request_from_either_client(self):
        with tempfile.TemporaryDirectory() as d:
            before = fake_server.ANSWERED
            code, said, trace, _ = self.capture(d, "--checks", "3", busy=True)
            self.assertEqual((code, fake_server.ANSWERED), (1, before), said)
            self.assertIn("NOT SHOWN", self.check(trace)[1])

    def test_a_changed_line_is_noticed(self):
        def edit(ev):
            self.first(ev, "gate", reason=None)["own"] += 1
        code, said = self.changed(edit)
        self.assertEqual(code, 1)
        self.assertIn("does not match the hash", said)
        self.assertIn("does not match the hash", self.changed(lambda ev: ev[:3] + ev[4:])[1])
        self.assertIn("is cut off", self.changed(lambda ev: ev[:-1])[1])
        self.assertEqual(self.changed(lambda ev: None)[0], 3)

    def test_a_decision_that_does_not_follow_from_the_recorded_numbers_is_noticed(self):
        """With hashes that fit: the reader's copy of the gate decides again from the numbers in the trace."""
        def looks_busy(ev):
            i = ev.index(self.first(ev, "gate", reason=None))
            ev[i - 1]["values"]["vllm:num_requests_running"] = 4
        def looks_idle(ev):
            ev[[i for i, e in enumerate(ev) if e["event"] == "gate" and e["reason"]][0] - 1]["values"]["vllm:num_requests_running"] = 0
        def sent_anyway(ev):
            i = [i for i, e in enumerate(ev) if e["event"] == "gate" and e["reason"]][0]
            return ev[:i + 1] + [dict(ev[i], event="send")] + ev[i + 1:]
        for change, words in ((looks_busy, "the gate decides otherwise"), (looks_idle, "the gate decides otherwise"),
                              (sent_anyway, "a request without a gate that let it through")):
            with self.subTest(words):
                code, said = self.changed(change, rechain=True)
                self.assertEqual(code, 1, said)
                self.assertIn(words, said)

    def test_each_part_of_the_claim_is_needed(self):
        def without(status, after):
            def change(ev):
                end = self.first(ev, "user_answer")["times"]["end"]
                for e in ev:
                    if e["event"] == "row" and e["status"] == status and (e["t"] > end) == after:
                        e["status"] = "error"
            return change
        def user_failed(ev):
            self.first(ev, "user_answer")["status"] = "error"
        def no_overlap(ev):
            self.first(ev, "user_answer")["times"]["end"] = self.first(ev, "user_send")["t"]
        def sent_while_open(ev):
            self.first(ev, "user_answer")["times"]["end"] = ev[-1]["t"]
        for change, words in ((without("ok", False), "no result before"), (without("ok", True), "no result after"),
                              (user_failed, "failed"), (no_overlap, "no deferral while"), (sent_while_open, "were sent while")):
            with self.subTest(words):
                code, said = self.changed(change, rechain=True)
                self.assertEqual(code, 1, said)
                self.assertIn(words, said)
                self.assertIn("NOT SHOWN", said)

    def test_saved_pages_are_compared_with_the_trace(self):
        with tempfile.TemporaryDirectory() as d:
            pages = os.path.join(d, "pages")
            self.assertEqual(self.capture(d, "--pages", pages)[0], 2)          # it makes no folder
            os.mkdir(pages)
            code, said, trace, _ = self.capture(d, "--pages", pages)
            self.assertEqual((code, self.check(trace, "--pages", pages)[0]), (3, 3), said)
            name = os.path.join(pages, sorted(os.listdir(pages))[0])
            with open(name, "ab") as f:
                f.write(b"vllm:num_requests_running 1\n")
            code, said = self.check(trace, "--pages", pages)
            self.assertEqual(code, 1)
            self.assertIn("the saved page does not say", said)
            os.remove(name)
            self.assertIn("cannot read the file", self.check(trace, "--pages", pages)[1])

    def test_the_run_file_must_be_the_one_of_this_trace(self):
        other = os.path.join(self.dir.name, "other.json")
        with open(self.run_file, encoding="utf-8") as f, open(other, "w", encoding="utf-8") as g:
            g.write(f.read().replace('"ok"', '"OK"', 1))
        code, said = self.check(self.trace, "--run", other)
        self.assertEqual(code, 1)
        self.assertIn("is not the run file of this trace", said)

    def test_a_file_that_is_no_trace_is_a_message(self):
        path = os.path.join(self.dir.name, "x.jsonl")
        for text in ("", "not json\n", "[1]\n", '{"event": "metrics"}\n', '{"event": "gate", "prev": "%s", "t": 1}\n' % ("0" * 64)):
            with self.subTest(text):
                with open(path, "w") as f:
                    f.write(text)
                self.assertEqual(self.check(path)[0], 1)
        self.assertEqual(self.check(os.path.join(self.dir.name, "gone"))[0], 1)

    def test_an_existing_trace_is_never_written_over(self):
        with open(self.trace, "rb") as f:
            before = f.read()
        code, said, _, _ = self.capture(self.dir.name)
        with open(self.trace, "rb") as f:
            self.assertEqual((code, f.read()), (2, before), said)

    def test_ctrl_c_ends_the_capture_and_leaves_no_finished_trace(self):
        """Before, the capture went on: it could wait 11 minutes for the second client, and named the hash of a run file
        that could be the one of an earlier run."""
        with tempfile.TemporaryDirectory() as d, mock.patch.object(lt.bg, "one_request", side_effect=KeyboardInterrupt):
            with open(os.path.join(d, "run.json"), "w", encoding="utf-8") as f:
                f.write("an earlier run")
            code, said, trace, out = self.capture(d)
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), "an earlier run")
            with open(trace, encoding="utf-8") as f:
                self.assertNotIn("capture_end", [json.loads(x)["event"] for x in f], "an interrupted capture was recorded as finished")
            self.assertEqual(code, 130, said)
            self.assertIn("the trace is not finished", said)
            self.assertEqual(self.check(trace)[0], 1)

    def test_a_capture_without_the_gate_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            code = lt.main(["capture", "--trace", os.path.join(self.dir.name, "n.jsonl"), "--server", "x", "--base", "http://127.0.0.1:9/v1",
                            "--model", "m", "--out", os.path.join(self.dir.name, "n.json")])
        self.assertEqual(code, 2)
        self.assertIn("--metrics-url", said.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.dir.name, "n.jsonl")))


if __name__ == "__main__":
    unittest.main()
