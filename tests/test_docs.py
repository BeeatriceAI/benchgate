"""The pages that a reader has to take on trust, held to what can be checked: every test that FAIL-CLOSED.md names
exists, CORRECTIONS.md is the list in corrections.json and fits the git history, every link between the pages leads
to a file, and every page that shows behaviour says that no real server was used, for as long as that is so."""
import glob, json, os, re, subprocess, sys, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
PAGES = sorted(glob.glob(os.path.join(ROOT, "*.md")) + [os.path.join(ROOT, "tests", "pages", "README.md")])
# the page, and the words with which it says that nothing here was seen on a real server
NO_REAL_SERVER = {"README.md": "It has never been run against a real server.",
                  "FAIL-CLOSED.md": "Not checked on a running server.",
                  "METRICS.md": "Not checked on a running server.",
                  "GUARANTEES.md": "There is no result from a real server yet",
                  "DEFECTS.md": "none of this was seen on a real one",
                  "CHANGELOG.md": "Not run against a live llama.cpp or vLLM server",
                  "tests/pages/README.md": "None of them was recorded from a running server."}


def text(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def git(*args):
    p = subprocess.run(("git",) + args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


def corrections():
    return json.loads(text("tests", "corrections.json"))


class Docs(unittest.TestCase):
    def test_every_test_named_in_the_fail_closed_table_exists(self):
        names = re.findall(r"`(test_\w+\.\w+\.test_\w+)`", text("FAIL-CLOSED.md"))
        rows = [x for x in text("FAIL-CLOSED.md").splitlines() if x.startswith("| ") and not x.startswith(("| What", "|---"))]
        self.assertTrue(rows)
        for row in rows:
            self.assertRegex(row, r"`test_\w+\.\w+\.test_\w+` \|$", "a row without a test")
        for name in names:
            module, cls, method = name.split(".")
            self.assertTrue(callable(getattr(getattr(__import__(module), cls), method, None)), name)

    def test_the_corrections_page_is_the_list_that_is_checked(self):
        lines = [x for x in text("CORRECTIONS.md").splitlines() if x.startswith("| ") and not x.startswith(("| Id", "|---"))]
        self.assertEqual(lines, ['| %s | "%s" | `%s` | %s (`%s`) | %s (`%s`) | %s |' % (
            r["id"], r["said"], r["file"], r["from"], r["first"], r["until"], r["removed"], r["true"]) for r in corrections()])

    def test_what_was_corrected_is_not_said_today(self):
        rows = corrections()
        self.assertTrue(rows)
        for r in rows:
            self.assertNotIn(r.get("text", r["said"]), text(r["file"]), r["id"])

    def test_the_corrections_fit_the_git_history(self):
        """The words were in the file at the first commit and just before the removing one, and not at the removing one."""
        if any(git("rev-parse", "--verify", "--quiet", r[k] + "^{commit}") is None for r in corrections() for k in ("first", "removed")):
            self.skipTest("the git history is not here (a downloaded archive, or a shallow clone)")
        for r in corrections():
            words = r.get("text", r["said"])
            at = lambda commit: (git("show", "%s:%s" % (commit, r["file"])) or "").replace("\r\n", "\n")
            self.assertIn(words, at(r["first"]), r["id"])
            self.assertIn(words, at(r["removed"] + "^"), r["id"])
            self.assertNotIn(words, at(r["removed"]), r["id"])
            for commit, day in ((r["first"], r["from"]), (r["removed"], r["until"])):
                self.assertEqual(git("show", "-s", "--format=%cs", commit).strip(), day, r["id"])

    def test_every_link_between_the_pages_leads_to_a_file(self):
        for page in PAGES:
            with open(page, encoding="utf-8") as f:
                links = re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", f.read())
            for link in links:
                if not re.match(r"[a-z]+:", link):
                    self.assertTrue(os.path.exists(os.path.join(os.path.dirname(page), link)), "%s -> %s" % (os.path.basename(page), link))

    def test_every_page_that_shows_behaviour_says_that_no_real_server_was_used(self):
        real = glob.glob(os.path.join(ROOT, "results", "RUN-*.json"))
        self.assertFalse(real, "there is a run against a real server now: say on each of these pages what was and was not run on it, "
                               "and change this test: %s" % ", ".join(NO_REAL_SERVER))
        for page, words in NO_REAL_SERVER.items():
            self.assertIn(words, text(*page.split("/")), page)


if __name__ == "__main__":
    unittest.main()
