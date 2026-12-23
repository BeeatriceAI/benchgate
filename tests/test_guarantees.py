"""Every row of GUARANTEES.md names a test. Take the guarantee out of the code in a temporary copy, and that
test must fail with the expected message; with the code as it is, it must pass (tools/revert_check.py)."""
import concurrent.futures, json, os, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import revert_check as rc


def load():
    with open(os.path.join(ROOT, "tests", "guarantees.json"), encoding="utf-8") as f:
        return json.load(f)


class Guarantees(unittest.TestCase):
    def test_each_named_test_fails_when_its_guarantee_is_taken_out(self):
        rows = load()
        self.assertTrue(rows)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            for row, why in zip(rows, pool.map(rc.problem, rows)):
                self.assertIsNone(why, row["id"])

    def test_the_table_is_the_list_that_is_checked(self):
        with open(os.path.join(ROOT, "GUARANTEES.md"), encoding="utf-8") as f:
            lines = [x.strip() for x in f if x.startswith("| ") and "`test_" in x]
        self.assertEqual(lines, ["| %s | %s | `%s` |" % (r["id"], r["guarantee"], r["test"]) for r in load()])


if __name__ == "__main__":
    unittest.main()
