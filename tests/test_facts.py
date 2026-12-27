"""The facts line of the README is the one tools/facts.py counts from the repository, so it cannot go stale."""
import contextlib, io, os, subprocess, sys, unittest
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


if __name__ == "__main__":
    unittest.main()
