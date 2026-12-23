"""The commit e-mail guard, on small throw-away repositories with example addresses."""
import contextlib, io, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
sys.path.insert(0, TOOLS)
import commit_email_check as guard

GOOD, BAD = "1+someone@users.noreply.github.com", "someone@example.com"
THIS_PYTHON = 'exec "%s" "$@"' % sys.executable.replace("\\", "/")
STORE_HINT = 'echo "Python was not found; run without arguments to install it"; exit 49'      # like the Windows placeholder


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

    def put(self, name, script):
        with open(os.path.join(self.path, name), "w", newline="\n") as f:
            f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(os.path.join(self.path, name), 0o755)

    def push(self, python=True, to="HEAD:refs/heads/sent"):
        """(exit code, output, was it pushed), with only this Python, or what put() left, for the hook to find."""
        if python:
            self.put("python3", THIS_PYTHON)
        others = [d for d in os.environ["PATH"].split(os.pathsep) if d and not any(
            os.path.lexists(os.path.join(d, n)) for n in ("python", "python3", "python.exe", "python3.exe"))]
        p = subprocess.run([shutil.which("git"), "-C", self.repo, "push", self.remote, to], stdin=subprocess.DEVNULL,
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

    def test_a_python3_that_only_prints_a_hint_is_passed_over(self):
        self.put("python3", STORE_HINT)
        self.put("python", THIS_PYTHON)
        rc, out, sent = self.push(python=False)
        self.assertIn("commit emails ok", out)
        self.assertEqual((rc, sent), (0, True), out)

    def test_behind_such_a_python3_another_address_is_still_stopped(self):
        self.commit(BAD, GOOD)
        self.put("python3", STORE_HINT)
        for python, why in ((THIS_PYTHON, "is not a GitHub noreply address"), (STORE_HINT, "python not found")):
            self.put("python", python)
            rc, out, sent = self.push(python=False)
            self.assertIn(why, out)
            self.assertEqual((rc, sent), (1, False), out)

    def test_a_hint_that_reports_success_is_not_taken_for_python(self):
        self.commit(BAD, GOOD)
        quiet = STORE_HINT.replace("exit 49", "exit 0")
        for python3, python, why in ((quiet, None, "python not found"), (STORE_HINT, quiet, "python not found"),
                                     (quiet, THIS_PYTHON, "is not a GitHub noreply address")):
            with self.subTest(python3=python3, python=python):
                self.put("python3", python3)
                if python:
                    self.put("python", python)
                rc, out, sent = self.push(python=False)
                self.assertEqual((rc, sent), (1, False), "pushed without a check: " + out)
                self.assertIn(why, out)

    def test_the_message_names_what_to_redo(self):
        """A tag is made again; rewriting commits would not change it."""
        def said():
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
                self.assertEqual(guard.main([self.repo]), 1)
            text = out.getvalue()
            self.assertNotIn(BAD, text)
            return "rewrite those commits" in text, "make those tags again" in text

        self.git("tag", "-a", "bad", "-m", "x", GIT_COMMITTER_NAME="A", GIT_COMMITTER_EMAIL=BAD)
        self.assertEqual(said(), (False, True), "tag only")
        self.commit(BAD, GOOD)
        self.assertEqual(said(), (True, True), "tag and commit")
        self.git("tag", "-d", "bad")
        self.assertEqual(said(), (True, False), "commit only")

    def test_the_hook_checks_the_tagger_of_a_pushed_tag(self):
        for name, who in (("good", GOOD), ("bad", BAD)):
            self.git("tag", "-a", name, "-m", "x", GIT_COMMITTER_EMAIL=who)
            rc, out, _ = self.push(to="refs/tags/" + name)
            self.assertEqual(rc, int(who == BAD), out)
        self.assertIn("tagger email is not a GitHub noreply address", out)
        self.assertEqual(subprocess.run(["git", "-C", self.remote, "tag"], stdout=subprocess.PIPE, text=True).stdout.split(), ["good"])

    def somebody_else_pushes(self):
        """A commit on the remote branch that this repository does not have."""
        self.assertEqual(self.push()[0], 0)
        who = dict(os.environ, GIT_AUTHOR_NAME="x", GIT_COMMITTER_NAME="x", GIT_AUTHOR_EMAIL=GOOD, GIT_COMMITTER_EMAIL=GOOD)
        theirs = subprocess.run(["git", "-C", self.remote, "commit-tree", "-p", "sent", "-m", "theirs", "sent^{tree}"], check=True,
                                stdout=subprocess.PIPE, text=True, env=who).stdout.strip()
        subprocess.run(["git", "-C", self.remote, "update-ref", "refs/heads/sent", theirs], check=True)
        return theirs

    def at_remote(self):
        return subprocess.run(["git", "-C", self.remote, "rev-parse", "sent"], stdout=subprocess.PIPE, text=True).stdout.strip()

    def test_if_somebody_else_pushed_first_git_says_so(self):
        theirs = self.somebody_else_pushes()
        self.commit(GOOD, GOOD)
        rc, out, _ = self.push()
        self.assertIn("commit emails ok", out)
        self.assertIn("fetch first", out)
        self.assertEqual((rc, self.at_remote()), (1, theirs), out)

    def test_if_somebody_else_pushed_first_the_whole_history_is_checked(self):
        """Also with a forced push, which would go through."""
        theirs = self.somebody_else_pushes()
        self.commit(BAD, GOOD)
        self.commit(GOOD, GOOD)
        for to in ("HEAD:refs/heads/sent", "+HEAD:refs/heads/sent"):
            rc, out, _ = self.push(to=to)
            self.assertIn("is not a GitHub noreply address", out)
            self.assertEqual((rc, self.at_remote()), (1, theirs), out)


if __name__ == "__main__":
    unittest.main()
