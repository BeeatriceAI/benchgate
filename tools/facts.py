"""The facts line of the README, counted from the repository itself, so that it cannot go stale.

    python tools/facts.py            # print the line
    python tools/facts.py --check    # exit 1 if the README does not carry exactly this line
    python tools/facts.py --write    # put it into the README, between the two facts marks

Every number is counted here: the tests by loading them (not by running them), the platforms and the
coverage floor from the CI workflow, the last release from CHANGELOG.md, the defects and guarantees from
their JSON lists, the runs against a real server from results/. tests/test_facts.py runs --check, so CI
fails when the line and the repository disagree. Standard library only.
"""
import glob, json, os, re, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BEGIN, END = "<!-- facts:begin -->", "<!-- facts:end -->"
SYSTEMS = {"ubuntu": "Linux", "windows": "Windows", "macos": "macOS"}


def text(*path) -> str:
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def version() -> str:
    return re.search(r'^__version__ = "([^"]+)"', text("benchgate.py"), re.M).group(1)


def facts() -> dict:
    """What the line says, as values."""
    release = re.search(r"^## (\d+\.\d+\.\d+) - (\d{4}-\d\d-\d\d)(?!.*never tagged)", text("CHANGELOG.md"), re.M)
    workflow = text(".github", "workflows", "tests.yml")
    platforms: dict = {}
    for system, python in re.findall(r'^\s*- \{os: ([a-z]+)[^,]*, python: "([\d.]+)"\}', workflow, re.M):
        platforms.setdefault(SYSTEMS[system], []).append(python)
    tests = unittest.TestLoader().discover(os.path.join(ROOT, "tests"), top_level_dir=os.path.join(ROOT, "tests"))
    return {"version": version(), "release": release.group(1), "released": release.group(2), "tests": tests.countTestCases(),
            "platforms": platforms, "coverage_floor": int(re.search(r"--fail-under=(\d+)", workflow).group(1)),
            "defects": len(json.loads(text("tests", "defects.json"))), "guarantees": len(json.loads(text("tests", "guarantees.json"))),
            "real_runs": len(glob.glob(os.path.join(ROOT, "results", "RUN-*.json")))}


def line() -> str:
    f = facts()
    state = "released" if f["version"] == f["release"] else "not released"
    ci = " and ".join("%s (Python %s)" % (system, ", ".join(versions)) for system, versions in f["platforms"].items())
    return ("**Facts**, counted by `python tools/facts.py` and compared with this line by the tests: "
            "version %s on `main`, %s; last release %s (%s); %d tests; CI on %s; CI fails under %d%% line and branch coverage"
            "; %d defects listed, each with a test that fails without its fix; %d guarantees, each with a test"
            "; runs against a real server: %d" % (f["version"], state, f["release"], f["released"], f["tests"], ci,
                                                   f["coverage_floor"], f["defects"], f["guarantees"], f["real_runs"]))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    readme, want = text("README.md"), line()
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
