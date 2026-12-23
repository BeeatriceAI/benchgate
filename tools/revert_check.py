"""Undo each fix listed in tests/defects.json in a temporary copy and check that its regression test
then fails, for the reason given, and passes again with the fix. Standard library only.

    python tools/revert_check.py            # all defects; or name some ids
    python tools/revert_check.py --history  # use the real file from git instead: the test must fail on
                                            # the parent of the fix commit and pass on the fix commit

Exit 0 only if every defect is proven. This shows that the tests notice these defects, nothing more.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def load():
    with open(os.path.join(ROOT, "tests", "defects.json"), encoding="utf-8") as f:
        return json.load(f)


def run_test(work, name):
    """("pass" | "fail" | "did not run", the error message)"""
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=os.path.join(work, "tests"), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return "did not run", "timeout"
    if "Ran 1 test" not in p.stdout or "_FailedTest" in p.stdout or "skipped=" in p.stdout:
        return "did not run", p.stdout[-300:]
    if p.returncode == 0:
        return "pass", ""
    starts = [m.start() for m in re.finditer(r"^[\w.]*(?:Error|Exception|IncompleteRead)\b", p.stdout, re.M)]
    return "fail", p.stdout[starts[-1] if starts else 0:]


def undone(text, undo):
    """The text with each fixed passage replaced by what it was before."""
    for step in undo:
        fixed, before = "\n".join(step["fixed"]), "\n".join(step["before"])
        if text.count(fixed) != 1:
            raise ValueError("the fixed text is in the file %d times, not once: %s" % (text.count(fixed), step["fixed"][0].strip()))
        text = text.replace(fixed, before)
    return text


def from_git(row, commit):
    p = subprocess.run(["git", "show", "%s:%s" % (commit, row["file"])], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise ValueError("git has no %s at %s (shallow clone?)" % (row["file"], commit))
    return p.stdout.decode("utf-8")


def problem(row, history=False):
    """None if this defect is proven, else why not."""
    with tempfile.TemporaryDirectory() as d:
        work = os.path.join(d, "repo")
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "__pycache__", "build", "*.egg-info"))
        target = os.path.join(work, row["file"])
        with open(target, encoding="utf-8") as f:
            now = f.read()
        try:
            if history:
                without, fixed = from_git(row, row["commit"] + "^"), from_git(row, row["commit"])
            else:
                without, fixed = undone(now, row["undo"]), now
        except ValueError as e:
            return str(e)
        for text, want in ((without, "fail"), (fixed, "pass")):
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            got, message = run_test(work, row["test"])
            state = "without the fix" if want == "fail" else "with the fix"
            if got == "did not run":
                return "the test did not run %s: %s" % (state, message)
            if got != want:
                return "%s the test %s %s" % (state, "still passes" if got == "pass" else "fails:", message)
            if want == "fail" and row["fails_with"] not in message:
                return "without the fix the test fails for another reason: %s" % message
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ids", nargs="*", help="only these defects")
    ap.add_argument("--history", action="store_true", help="use the file from git before and at the fix commit")
    ns = ap.parse_args(argv)
    rows = [r for r in load() if not ns.ids or r["id"] in ns.ids]
    bad = 0
    for r in rows:
        why = problem(r, ns.history)
        bad += why is not None
        print("%s %s: %s" % ("PROVEN" if why is None else "NOT SHOWN", r["id"], why or r["test"]))
    print("%d of %d defects: the test fails without the fix and passes with it" % (len(rows) - bad, len(rows)))
    return 0 if rows and not bad and not set(ns.ids) - {r["id"] for r in rows} else 1


if __name__ == "__main__":
    sys.exit(main())
