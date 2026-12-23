#!/usr/bin/env python3
"""Fail if any commit author, committer or tagger email is not a GitHub noreply address.

Allowed by default: addresses ending in @users.noreply.github.com. A repository can list extra exact
addresses (one per line, # comments) in .commit-email-allow at its root; keep that file short and only
list addresses that are already public.

Offending emails are never printed (CI logs are public); only the commit, the role and a count are.

Usage:
  python tools/commit_email_check.py [REPO] [--rev REV ...] [--allow-file FILE]
  python tools/commit_email_check.py --pre-push REPO < stdin-of-git-pre-push-hook
Exit codes: 0 clean, 1 offending address found, 2 bad input or git failure.
"""
import argparse
import os
import re
import subprocess
import sys

NOREPLY = re.compile(r"^[^@\s]+@users\.noreply\.github\.com$", re.IGNORECASE)
ZERO = "0" * 40


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "git failed")
    return p.stdout


def load_allow(path):
    out = set()
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip().lower()
                if line:
                    out.add(line)
    return out


def allowed(email, extra):
    e = email.strip().lower()
    return bool(NOREPLY.match(e)) or e in extra


def scan(repo, revs=None, extra=frozenset(), tags=True):
    """Return a list of (sha7, role) for every disallowed address."""
    everything = not revs
    revs = revs or ["HEAD", "--branches", "--tags"]      # HEAD: CI has no local branch for a pull request
    bad = []
    out = git(repo, "log", "--format=%H%x09%ae%x09%ce", *revs)
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        sha, ae, ce = parts
        if not allowed(ae, extra):
            bad.append((sha[:7], "author"))
        if not allowed(ce, extra):
            bad.append((sha[:7], "committer"))
    if tags and everything:
        out = git(repo, "for-each-ref", "refs/tags", "--format=%(refname:short)%09%(taggeremail)")
        for line in out.splitlines():
            name, _, em = line.partition("\t")
            em = em.strip().strip("<>")
            if em and not allowed(em, extra):
                bad.append((name, "tagger"))
    return bad


def pre_push_revs(lines):
    """Turn pre-push hook stdin lines into rev arguments (new commits only)."""
    revs = []
    for line in lines:
        f = line.split()
        if len(f) < 4:
            continue
        _, local, _, remote = f[:4]
        if local == ZERO:
            continue  # deleting a ref
        revs.append(local)
        if remote != ZERO:
            revs.append("^" + remote)
    return revs


def known(repo, rev):
    return subprocess.run(["git", "-C", repo, "cat-file", "-e", rev], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def pushed_taggers(repo, revs, extra=frozenset()):
    """(sha7, "tagger") for every annotated tag in revs, or inside such a tag, with a disallowed address."""
    bad = []
    for sha in revs:
        while git(repo, "cat-file", "-t", sha).strip() == "tag":
            head = dict(x.partition(" ")[::2] for x in git(repo, "cat-file", "tag", sha).split("\n\n", 1)[0].splitlines())
            em = head.get("tagger", "").rpartition("<")[2].partition(">")[0]
            if em and not allowed(em, extra):
                bad.append((sha[:7], "tagger"))
            sha = head["object"]
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("repo", nargs="?", default=".")
    ap.add_argument("--rev", action="append", help="limit to these revisions (default: HEAD, all branches and tags)")
    ap.add_argument("--allow-file", help="extra exact addresses (default: REPO/.commit-email-allow)")
    ap.add_argument("--pre-push", action="store_true", help="read git pre-push hook lines on stdin")
    a = ap.parse_args(argv)
    try:
        extra = load_allow(a.allow_file or os.path.join(a.repo, ".commit-email-allow"))
        revs = a.rev
        if a.pre_push:
            revs = pre_push_revs(sys.stdin.read().splitlines())
            if not revs:
                return 0
            # somebody else pushed first: git here does not know that commit, so check the whole history
            revs = [r for r in revs if not r.startswith("^") or known(a.repo, r[1:])]
        bad = scan(a.repo, revs, extra)
        if a.pre_push:
            bad += pushed_taggers(a.repo, [r for r in revs if not r.startswith("^")], extra)
        ident = git(a.repo, "config", "user.email").strip() if a.pre_push else ""
    except (RuntimeError, OSError) as e:
        print("commit_email_check: " + str(e), file=sys.stderr)
        return 2
    if a.pre_push and ident and not allowed(ident, extra):
        print("FAIL: git config user.email is not a GitHub noreply address; fix it before committing.")
        return 1
    for what, role in bad:
        print("FAIL: %s %s email is not a GitHub noreply address" % (what, role))
    if bad:
        roles = {role for _, role in bad}
        redo = ["rewrite those commits (keep content)"] * bool(roles - {"tagger"}) + ["make those tags again"] * ("tagger" in roles)
        print("%d disallowed address(es). Set user.email to your ID+name@users.noreply.github.com address, "
              "then %s." % (len(bad), " and ".join(redo)))
        return 1
    print("commit emails ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
