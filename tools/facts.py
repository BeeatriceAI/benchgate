"""The facts line of the README, counted from the repository itself, so that it cannot go stale.

    python tools/facts.py            # print the line
    python tools/facts.py --check    # exit 1 if the README does not carry exactly this line
    python tools/facts.py --write    # put it into the README, between the two facts marks

Every number is counted here: the tests by loading them (not by running them), the platforms and the
coverage floor from the CI workflow, the last release from CHANGELOG.md (with git here, its tag must exist,
unless it is the version in the code, which is then being prepared), the defects and the release that has each
fix from tests/defects.json, the runs against a real server from results/RUN-*.json. tests/test_facts.py runs
--check, so CI fails when the line and the repository disagree. Standard library only.
"""
import glob, json, os, re, subprocess, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BEGIN, END = "<!-- facts: written by tools/facts.py, do not edit by hand -->", "<!-- /facts -->"
SYSTEMS = {"ubuntu": "Linux", "windows": "Windows", "macos": "macOS"}


def text(*path) -> str:
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def version() -> str:
    return re.search(r'^__version__ = "([^"]+)"', text("benchgate.py"), re.M).group(1)


def defects() -> list:
    return json.loads(text("tests", "defects.json"))


def tags() -> list:
    """The tags of this repository; none if there is no git, or if git answers for a repository around this folder."""
    def git(*args):
        return subprocess.run(("git",) + args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30).stdout.decode("utf-8", "replace").strip()
    try:
        top = git("rev-parse", "--show-toplevel")
        return git("tag", "--list").split() if top and os.path.samefile(top, ROOT) else []
    except (OSError, subprocess.TimeoutExpired):
        return []


def facts() -> dict:
    """What the line says, as values."""
    release = re.search(r"^## (\d+\.\d+\.\d+) - (\d{4}-\d\d-\d\d)(?!.*never tagged)", text("CHANGELOG.md"), re.M)
    workflow = text(".github", "workflows", "tests.yml")
    platforms: dict = {}
    for system, python in re.findall(r'^\s*- \{os: ([a-z]+)[^,]*, python: "([\d.]+)"\}', workflow, re.M):
        platforms.setdefault(SYSTEMS[system], []).append(python)
    loader = unittest.TestLoader()
    tests = loader.discover(os.path.join(ROOT, "tests"), top_level_dir=os.path.join(ROOT, "tests"))
    if loader.errors:
        raise ValueError("a test file does not load, so the tests cannot be counted: %s" % loader.errors[0][-300:])
    known = tags()
    if known and "v" + release.group(1) not in known and release.group(1) != version():
        raise ValueError("CHANGELOG.md names release %s, but git has no tag v%s" % (release.group(1), release.group(1)))
    return {"version": version(), "release": release.group(1), "released": release.group(2), "tests": tests.countTestCases(),
            "platforms": platforms, "coverage_floor": int(re.search(r"--fail-under=(\d+)", workflow).group(1)),
            "defects": len(defects()), "not_released": sum(d["release"] is None for d in defects()),
            "real_runs": len(glob.glob(os.path.join(ROOT, "results", "RUN-*.json")))}


def line() -> str:
    f = facts()
    ci = " and ".join("%s (Python %s)" % (system, ", ".join(versions)) for system, versions in f["platforms"].items())
    return "; ".join([
        "**Facts**, counted by `tools/facts.py` and checked in CI: %d tests" % f["tests"],
        "coverage floor %d%%" % f["coverage_floor"],
        "CI on " + ci,
        "last release %s, %s" % (f["release"], f["released"]),
        "%d defects listed, the fixes of %d are not in that release" % (f["defects"], f["not_released"]),
        "runs against a real server: %d" % f["real_runs"]])


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        readme, want = text("README.md"), line()
    except ValueError as e:
        print("facts: %s" % e)
        return 1
    if argv == ["--check"]:
        have = re.search(re.escape(BEGIN) + r"\n(.*)\n" + re.escape(END), readme, re.S)
        if not have or have.group(1) != want:
            print("README.md does not carry the facts line; run python tools/facts.py --write\nwanted: %s\nfound:  %s"
                  % (want, have.group(1) if have else "no facts marks"))
            return 1
        print("the facts line in README.md is current")
        return 0
    if argv == ["--write"]:
        if readme.count(BEGIN) != 1 or readme.count(END) != 1:
            print("README.md needs one line %s and one line %s" % (BEGIN, END))
            return 1
        new = re.sub(re.escape(BEGIN) + r".*" + re.escape(END), lambda m: "%s\n%s\n%s" % (BEGIN, want, END), readme, flags=re.S)
        with open(os.path.join(ROOT, "README.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
        return 0
    if argv:
        print(__doc__)
        return 2
    print(want)
    return 0


if __name__ == "__main__":
    sys.exit(main())
