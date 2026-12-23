"""The commit e-mail guard, on small throw-away repositories with example addresses."""
import contextlib, io, os, subprocess, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import commit_email_check as guard

GOOD, BAD = "1+someone@users.noreply.github.com", "someone@example.com"


class Guard(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = t.name
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}      # also when run from a git hook
        env = mock.patch.dict(os.environ, dict(clean, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.git("config", "user.name", "Example")
        self.commit(GOOD, GOOD)

    def git(self, *args, **env):
        return subprocess.run(["git", "-C", self.repo] + list(args), check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, env=dict(os.environ, **env)).stdout.strip()

    def commit(self, author, committer):
        self.git("commit", "-q", "--allow-empty", "-m", "x", GIT_AUTHOR_EMAIL=author, GIT_COMMITTER_EMAIL=committer)
        return self.git("rev-parse", "HEAD")

    def check(self, *args, stdin=""):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            rc = guard.main(list(args) + [self.repo])
        self.assertNotIn(BAD, out.getvalue())           # CI logs are public
        return rc, out.getvalue()

    def test_noreply_addresses_pass(self):
        self.assertEqual(self.check()[0], 0)

    def test_other_author_committer_or_tagger_fails(self):
        first = self.git("rev-parse", "HEAD")
        for author, committer, role in ((BAD, GOOD, "author"), (GOOD, BAD, "committer"), (GOOD + ".example.com", GOOD, "author")):
            self.commit(author, committer)
            rc, out = self.check()
            self.assertEqual(rc, 1, role)
            self.assertIn(role + " email", out)
            self.git("update-ref", "HEAD", first)
        self.git("tag", "-a", "v1", "-m", "x", GIT_COMMITTER_EMAIL=BAD)
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("v1 tagger email", out)

    def test_a_commit_that_is_on_no_local_branch_is_checked(self):
        """CI checks out a pull request without a local branch."""
        self.git("checkout", "-q", "--detach")
        self.commit(BAD, GOOD)
        self.assertEqual(self.check()[0], 1)

    def test_only_a_listed_exact_address_is_allowed(self):
        self.commit(BAD, GOOD)
        for listed, want in (("other@example.com", 1), ("# " + BAD, 1), (BAD.upper() + "  # public", 0)):
            with open(os.path.join(self.repo, ".commit-email-allow"), "w") as f:
                f.write(listed + "\n")
            self.assertEqual(self.check()[0], want, listed)

    def test_a_folder_that_is_not_a_repository_is_an_error(self):
        with tempfile.TemporaryDirectory() as self.repo:
            self.assertEqual(self.check()[0], 2)

    def test_pre_push_checks_the_new_commits_and_the_configured_address(self):
        old = self.commit(BAD, GOOD)
        self.git("config", "user.email", GOOD)
        new = self.commit(GOOD, GOOD)
        line = "refs/heads/a %s refs/heads/a %s\n"
        self.assertEqual(self.check("--pre-push", stdin=line % (new, old))[0], 0)
        self.assertEqual(self.check("--pre-push", stdin=line % (new, guard.ZERO))[0], 1)
        self.git("config", "user.email", BAD)
        self.assertEqual(self.check("--pre-push", stdin=line % (new, old))[0], 1)


if __name__ == "__main__":
    unittest.main()
