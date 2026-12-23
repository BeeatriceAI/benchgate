"""Undo every fix listed in defects.json in a temporary copy: the named test must fail without the fix
and pass with it (tools/revert_check.py). Also check that the tool itself can say no."""
import contextlib, io, os, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import revert_check as rc


class Defects(unittest.TestCase):
    def test_every_undone_fix_makes_its_test_fail(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = rc.main([])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(out.getvalue().count("PROVEN"), len(rc.load()))

    def test_the_document_names_every_defect_commit_and_test(self):
        with open(os.path.join(ROOT, "DEFECTS.md"), encoding="utf-8") as f:
            lines = [x for x in f if x.startswith("| ") and "`test_" in x]
        rows = rc.load()
        self.assertEqual(len(lines), len(rows))
        for line, row in zip(lines, rows):
            for key in ("id", "commit", "test"):
                self.assertIn(row[key], line)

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

    def test_an_empty_list_or_an_unknown_id_is_not_a_pass(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rc.main(["no-such-id"]), 1)


if __name__ == "__main__":
    unittest.main()
