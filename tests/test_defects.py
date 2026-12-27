"""Undo every fix listed in defects.json in a temporary copy: the named test must fail without the fix
and pass with it (tools/revert_check.py). Also check that the tool itself can say no."""
import contextlib, io, os, sys, tempfile, unittest
from unittest import mock
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import revert_check as rc


class Defects(unittest.TestCase):
    def test_every_undone_fix_makes_its_test_fail(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = rc.main([])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(out.getvalue().count("PROVEN"), len(rc.load()))

    def test_the_document_names_every_defect_date_commit_and_test(self):
        with open(os.path.join(ROOT, "DEFECTS.md"), encoding="utf-8") as f:
            lines = [x for x in f if x.startswith("| ") and "`test_" in x]
        rows = rc.load()
        self.assertEqual(len(lines), len(rows))
        for line, row in zip(lines, rows):
            for key in ("id", "commit", "test"):
                self.assertIn(row[key], line)
            self.assertTrue(line.startswith("| %s | %s | %s | " % (row["id"], row["fixed"], row["release"] or "not yet")), line)

    def test_a_harmless_undo_a_wrong_reason_or_a_missing_test_is_not_proof(self):
        good = rc.load()[0]
        self.assertIsNone(rc.problem(good))
        harmless = dict(good, undo=[{"fixed": ["from __future__ import annotations"], "before": ["from __future__ import annotations  #"]}])
        self.assertIn("still passes", rc.problem(harmless))
        self.assertIn("another reason", rc.problem(dict(good, fails_with="no such message")))
        self.assertIn("did not run", rc.problem(dict(good, test=good["test"] + "_gone")))
        self.assertIn("0 times", rc.problem(dict(good, undo=[{"fixed": ["not in the file"], "before": [""]}])))
        broken = dict(good, undo=[{"fixed": ["from __future__ import annotations"], "before": ["def ("]}])
        self.assertIn("did not run", rc.problem(broken))

    def one_test(self, body, **row):
        """problem() for a tiny project: x.py says FIXED = True, and this is the body of its only test."""
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(os.path.join(root, "tests"))
            for name, text in (("x.py", "FIXED = True\n"),
                               ("tests/test_x.py", "import os, sys, unittest\nsys.path.insert(0, '..')\nimport x\n"
                                "class Stop(Exception): pass\nclass T(unittest.TestCase):\n    def test(self):\n"
                                "        if not x.FIXED:\n            " + body + "\n")):
                with open(os.path.join(root, name), "w") as f:
                    f.write(text)
            base = dict(file="x.py", test="test_x.T.test", fails_with="planned", undo=[{"fixed": ["= True"], "before": ["= False"]}])
            with mock.patch.object(rc, "ROOT", root):
                return rc.problem(dict(base, **row))

    def test_only_the_final_error_line_counts_as_the_reason(self):
        self.assertIsNone(self.one_test("raise ValueError('planned')"))
        other = "raise OSError('disk full')  # planned"
        self.assertIn("another reason", self.one_test(other))
        with mock.patch.dict(os.environ, FORCE_COLOR="1"):              # coloured output hides the error line
            self.assertIn("another reason", self.one_test(other))
            self.assertIsNone(self.one_test("raise ValueError('planned')"))
        self.assertIn("no error line", self.one_test("raise Stop('x')  # planned"))
        self.assertIn("another reason", self.one_test("print('ValueError: planned'); raise OSError('disk full')"))
        self.assertIn("did not run", self.one_test("print('Ran 1 test\\nAssertionError: planned', flush=True); os._exit(3)"))

    def test_a_row_without_an_expected_message_is_refused(self):
        for empty in ("", " ", None):
            self.assertIn("fails_with is empty", self.one_test("raise ValueError('planned')", fails_with=empty))

    def test_a_hanging_test_that_leaves_a_process_behind_is_a_timeout(self):
        body = "import subprocess; subprocess.run([sys.executable, '-c', 'import time; time.sleep(6)'])"
        with mock.patch.object(rc, "TIMEOUT", 2):
            self.assertIn("timeout", self.one_test(body))

    def test_the_failing_line_must_be_the_one_named(self):
        self.assertIsNone(self.one_test("self.assertTrue([])", fails_with="[] is not true", fails_at="assertTrue([])"))
        self.assertIn("another line", self.one_test("self.assertTrue([])", fails_with="[] is not true", fails_at="self.gate("))
        for row in rc.load():
            if any(x in row["fails_with"] for x in ("is not true", "is not false", "0 == 0", "0 != 1")):
                self.assertTrue(row.get("fails_at"), row["id"])          # such a message fits many assertions

    def test_a_file_outside_the_copy_is_never_written(self):
        with tempfile.TemporaryDirectory() as d:
            victim = os.path.join(d, "x.py")
            with open(victim, "w") as f:
                f.write("FIXED = True\n")
            for name in (victim, "../x.py", "tests/../../x.py"):
                self.assertIn("inside", self.one_test("raise ValueError('planned')", file=name))
            with open(victim) as f:
                self.assertEqual(f.read(), "FIXED = True\n")

    def test_an_empty_list_or_an_unknown_id_is_not_a_pass(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rc.main(["no-such-id"]), 1)


if __name__ == "__main__":
    unittest.main()
