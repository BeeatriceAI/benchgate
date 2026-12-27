"""The facts line of the README is the one tools/facts.py counts from the repository, so it cannot go stale."""
import contextlib, io, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))


class Facts(unittest.TestCase):
    def check(self):
        return subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "facts.py"), "--check"],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)

    def test_the_readme_carries_the_line_that_the_script_counts(self):
        p = self.check()
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_the_version_is_the_same_in_the_code_the_package_and_the_changelog(self):
        import facts
        version = facts.version()
        self.assertIn('version = "%s"' % version, facts.text("pyproject.toml"))
        self.assertRegex(facts.text("CHANGELOG.md"), r"(?m)^## (Unreleased \(%s\)|%s - )" % (version, version))

    def test_a_stale_line_is_noticed(self):
        import facts
        readme = facts.text("README.md")
        self.assertEqual(readme.count(facts.BEGIN), 1)
        marked = readme[readme.index(facts.BEGIN) + len(facts.BEGIN) + 1:readme.index(facts.END) - 1]
        stale = marked.replace(" tests;", "1 tests;")
        self.assertNotEqual(stale, marked)
        with mock.patch.object(facts, "line", lambda: stale), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(facts.main(["--check"]), 1)
        self.assertIn("does not carry the facts line", said.getvalue())

    def in_another_repository(self, folder, change=None):
        """facts.py --check in a copy without git history that lies inside a repository with a tag of its own."""
        def git(*args):
            subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.com") + args, cwd=folder, check=True, stdout=subprocess.DEVNULL)
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "x")
        git("tag", "v9.9")
        copy = os.path.join(folder, "copy")
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", "build", "*.egg-info"))
        if change:
            git("init", "-q", "copy")
            change(copy)
        return subprocess.run([sys.executable, "-B", os.path.join(copy, "tools", "facts.py")] + ([] if change else ["--check"]),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)

    def test_the_tags_of_another_repository_around_an_archive_are_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.in_another_repository(d)
            self.assertEqual(p.returncode, 0, p.stdout)

    def test_a_release_that_is_being_prepared_needs_no_tag_yet(self):
        """The changelog names the new release in the commit that will get the tag, so the tag comes later."""
        def prepare(copy, version="0.9.0"):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x"], cwd=copy, check=True)
            subprocess.run(["git", "tag", "v0.2.0"], cwd=copy, check=True)
            for name, old, new in (("CHANGELOG.md", "## 0.2.0 - ", "## 0.9.0 - 2027-01-01\n\n## 0.2.0 - "),
                                   ("benchgate.py", '__version__ = "0.3.0.dev0"', '__version__ = "%s"' % version)):
                with open(os.path.join(copy, name), encoding="utf-8") as f:
                    text = f.read().replace(old, new, 1)
                with open(os.path.join(copy, name), "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
        with tempfile.TemporaryDirectory() as d:
            p = self.in_another_repository(d, prepare)
            self.assertEqual(p.returncode, 0, p.stdout)
            self.assertIn("last release 0.9.0", p.stdout)
        with tempfile.TemporaryDirectory() as d:
            p = self.in_another_repository(d, lambda copy: prepare(copy, "0.9.1.dev0"))
            self.assertEqual(p.returncode, 1, p.stdout)
            self.assertIn("git has no tag v0.9.0", p.stdout)

    def test_the_release_of_each_fix_fits_the_tags(self):
        """The release column of DEFECTS.md: the first tag that holds the fix commit, or none."""
        import facts
        tags = facts.tags()
        if not tags:
            self.skipTest("the tags are not here (a downloaded archive, or a clone without tags)")
        for d in facts.defects():
            p = subprocess.run(["git", "tag", "--list", "v*", "--contains", d["commit"], "--sort=v:refname"], cwd=ROOT, stdout=subprocess.PIPE, text=True)
            self.assertEqual(p.returncode, 0, d["id"])
            first = (p.stdout.split() or [None])[0]
            if first is None and d["release"] == facts.version():
                continue                        # a release that is being prepared
            self.assertEqual(first, d["release"] and "v" + d["release"], d["id"])


if __name__ == "__main__":
    unittest.main()
