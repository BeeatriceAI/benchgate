"""Undo each fix listed in tests/defects.json in a temporary copy and check that its regression test
then fails, for the reason given, and passes again with the fix. The undone passage brings the old
behaviour back; it is not always the old code word for word. Standard library only.

    python tools/revert_check.py            # all defects; or name some ids
    python tools/revert_check.py --history  # use the real file from git instead: the test must fail on
                                            # the parent of the fix commit and pass on the fix commit,
                                            # and the commit must carry the date that the row gives

Exit 0 only if every defect is proven. This shows that the tests notice these defects, nothing more.
"""
import argparse, concurrent.futures, json, os, re, shutil, subprocess, sys, tempfile
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def load():
    with open(os.path.join(ROOT, "tests", "defects.json"), encoding="utf-8") as f:
        return json.load(f)


TIMEOUT = 120
# the report unittest prints for one test that failed; what the test itself prints is outside it
REPORT = re.compile(r"^={70}\n(?:FAIL|ERROR): .*?\n-{70}\n(.*)^-{70}\nRan 1 test in [^\n]*\n\nFAILED \((?:failures|errors)=\d+\)", re.S | re.M)


def run_test(work, name):
    """("pass" | "fail" | "did not run", the final error message, the traceback)"""
    env = dict(os.environ, NO_COLOR="1", PYTHON_COLORS="0")
    env.pop("FORCE_COLOR", None)                   # colour codes would hide the error line
    with tempfile.TemporaryFile() as out:          # not a pipe: a process the test left behind could keep that open
        try:
            code = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=os.path.join(work, "tests"), env=env,
                                  stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            return "did not run", "timeout", ""
        out.seek(0)
        text = "\n".join(out.read().decode("utf-8", "replace").splitlines())
    if code == 0 and re.search(r"^Ran 1 test in .*\n\nOK$", text, re.M):
        return "pass", "", ""
    report = REPORT.search(text)
    if code == 0 or not report or "_FailedTest" in text:
        return "did not run", text[-300:], ""
    trace = report.group(1)
    starts = [m.start() for m in re.finditer(r"^[\w.]*(?:Error|Exception|IncompleteRead)\b", trace, re.M)]
    return "fail", trace[starts[-1]:] if starts else "", trace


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
    if not (row.get("fails_with") or "").strip():
        return "fails_with is empty: any failure would do"
    if os.path.isabs(row["file"]) or os.path.splitdrive(row["file"])[0] or ".." in re.split(r"[\\/]", row["file"]):
        return "file must be a path inside the repository"
    d = tempfile.mkdtemp()
    try:
        work = os.path.join(d, "repo")
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "__pycache__", "build", "*.egg-info"))
        target = os.path.join(work, row["file"])
        with open(target, encoding="utf-8") as f:
            now = f.read()
        try:
            if history:
                without, fixed = from_git(row, row["commit"] + "^"), from_git(row, row["commit"])
                dated = subprocess.run(["git", "show", "-s", "--format=%cs", row["commit"]], cwd=ROOT, stdout=subprocess.PIPE).stdout.decode().strip()
                if dated != row.get("fixed"):
                    return "the fix commit is dated %s, the row says %s" % (dated, row.get("fixed"))
            else:
                without, fixed = undone(now, row["undo"]), now
        except ValueError as e:
            return str(e)
        for text, want in ((without, "fail"), (fixed, "pass")):
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            got, message, trace = run_test(work, row["test"])
            state = "without the fix" if want == "fail" else "with the fix"
            if got == "did not run":
                return "the test did not run %s: %s" % (state, message)
            if got != want:
                return "%s the test %s %s" % (state, "still passes" if got == "pass" else "fails:", message)
            if want == "fail" and not message:
                return "without the fix the test fails, but there is no error line to compare: %s" % trace
            if want == "fail" and row["fails_with"] not in message:
                return "without the fix the test fails for another reason: %s" % message
            if want == "fail" and row.get("fails_at", "") not in trace:
                return "without the fix the test fails at another line: %s" % trace
        return None
    finally:
        shutil.rmtree(d, ignore_errors=True)       # on Windows a process left behind can hold the folder


def main(argv=None):
    ap = argparse.ArgumentParser(description="Undo each listed fix and check that its test fails.")
    ap.add_argument("ids", nargs="*", help="only these defects")
    ap.add_argument("--history", action="store_true", help="use the file from git before and at the fix commit")
    ns = ap.parse_args(argv)
    rows = [r for r in load() if not ns.ids or r["id"] in ns.ids]
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:         # each row has a copy and a process of its own
        for r, why in zip(rows, pool.map(lambda r: problem(r, ns.history), rows)):
            bad += why is not None
            print("%s %s: %s" % ("PROVEN" if why is None else "NOT SHOWN", r["id"], why or r["test"]))
    print("%d of %d defects: the test fails without the fix and passes with it" % (len(rows) - bad, len(rows)))
    return 0 if rows and not bad and not set(ns.ids) - {r["id"] for r in rows} else 1


if __name__ == "__main__":
    sys.exit(main())
