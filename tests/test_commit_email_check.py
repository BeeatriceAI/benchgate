"""The commit e-mail guard, on small throw-away repositories with example addresses."""
import contextlib, io, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
sys.path.insert(0, TOOLS)
import commit_email_check as guard

GOOD, BAD = "1+someone@users.noreply.github.com", "someone@example.com"


class Repo(unittest.TestCase):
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


class Guard(Repo):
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


class RealPush(Repo):
    """The program as CI starts it, and a real `git push` through the installed hook. The identity is
    set only in the temporary repository, and the remote is a folder next to it."""
    def setUp(self):
        super().setUp()
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.remote, self.path = os.path.join(t.name, "remote.git"), os.path.join(t.name, "path")
        subprocess.run(["git", "init", "-q", "--bare", self.remote], check=True)
        self.git("config", "user.email", GOOD)
        os.makedirs(os.path.join(self.repo, "tools"))
        shutil.copy(os.path.join(TOOLS, "commit_email_check.py"), os.path.join(self.repo, "tools"))
        hooks = os.path.join(self.repo, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        shutil.copy(os.path.join(TOOLS, "hooks", "pre-push"), hooks)            # as `cp` does, with the file mode
        os.mkdir(self.path)

    def push(self, python=True):
        """(exit code, output, was it pushed), with only this Python, or none, for the hook to find."""
        if python:
            with open(os.path.join(self.path, "python3"), "w", newline="\n") as f:
                f.write('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable.replace("\\", "/"))
            os.chmod(os.path.join(self.path, "python3"), 0o755)
        others = [d for d in os.environ["PATH"].split(os.pathsep) if d and not any(
            os.path.lexists(os.path.join(d, n)) for n in ("python", "python3", "python.exe", "python3.exe"))]
        p = subprocess.run([shutil.which("git"), "-C", self.repo, "push", self.remote, "HEAD:refs/heads/sent"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=dict(os.environ, PATH=os.pathsep.join([self.path] + others)))
        sent = subprocess.run(["git", "-C", self.remote, "rev-parse", "-q", "--verify", "refs/heads/sent"], stdout=subprocess.DEVNULL).returncode == 0
        self.assertNotIn(BAD, p.stdout)
        return p.returncode, p.stdout, sent

    def program(self):
        p = subprocess.run([sys.executable, "-B", os.path.join(TOOLS, "commit_email_check.py"), self.repo], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True)
        self.assertNotIn(BAD, p.stdout)
        return p.returncode

    def test_the_program_exits_0_for_an_allowed_and_1_for_another_address(self):
        self.assertEqual(self.program(), 0)
        self.commit(BAD, GOOD)
        self.assertEqual(self.program(), 1)

    def test_the_hook_lets_an_allowed_address_through(self):
        rc, out, sent = self.push()
        self.assertEqual((rc, sent), (0, True), out)
        self.assertIn("commit emails ok", out)                                  # the hook ran, not only git

    def test_the_hook_stops_another_address_before_anything_is_sent(self):
        for author, committer in ((BAD, GOOD), (GOOD, BAD)):
            self.commit(author, committer)
            rc, out, sent = self.push()
            self.assertEqual((rc, sent), (1, False), out)
            self.assertIn("is not a GitHub noreply address", out)
            self.git("update-ref", "HEAD", "HEAD^")

    def test_the_hook_stops_the_push_if_it_finds_no_python(self):
        self.commit(BAD, GOOD)
        rc, out, sent = self.push(python=False)
        self.assertIn("python not found", out)
        self.assertEqual((rc, sent), (1, False), "pushed without a check: " + out)


if __name__ == "__main__":
    unittest.main()
