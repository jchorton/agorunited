"""Git, and nothing clever.

These jobs never write to the live site. Published content leaves a job as a
commit on a branch of this public repository and a pull request for the owner,
who reads it and merges it. The owner's merge is the only thing that makes a
rating or a new problem public.

The queue's own bookkeeping — statuses, decision records, the spend ledger —
goes straight to the private repository's default branch, because none of it is
published and nobody reviews it.
"""

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

BRANCH = re.compile(r"[a-z0-9/_-]+")


def git(repo: Path, *args, check=True):
    """Run git in `repo`. Note that git reads any relative path argument from
    the repository, not from the working directory, so callers pass absolute
    paths."""
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=False,
    )
    if check and done.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {repo}:\n{done.stderr.strip()}")
    return done.stdout.strip()


def changed(repo: Path, *paths) -> bool:
    return bool(git(repo, "status", "--porcelain", "--",
                    *[str(Path(p).resolve()) for p in paths]))


def commit(repo: Path, message: str, paths, push_to=None) -> bool:
    """Commit the given paths. Returns whether there was anything to commit."""
    # Absolute paths, always. `git -C <repo>` reads a relative path from the
    # repository, not from where the job was started, so "../submissions/state"
    # became "outside repository" and the spend ledger went uncommitted — which
    # is the one thing that must never happen, because an unrecorded spend is
    # invisible to the ceiling.
    #
    # A directory that does not exist yet is not an error either: a new install
    # has no queue/ or decisions/ until the droplet or the first decision makes
    # one.
    paths = [str(Path(p).resolve()) for p in paths if Path(p).exists()]
    if not paths:
        return False
    git(repo, "add", "--", *paths)
    if not git(repo, "diff", "--cached", "--name-only", "--", *paths):
        return False
    git(repo, "commit", "-q", "-m", message)
    if push_to:
        git(repo, "push", "-q", "-u", "origin", push_to)
    return True


def open_branch(repo: Path, name: str, base: str) -> str:
    if not BRANCH.fullmatch(name):
        raise ValueError(name)
    git(repo, "fetch", "-q", "origin", base)
    git(repo, "checkout", "-q", "-B", name, f"origin/{base}")
    return name


def branch_name(job: str) -> str:
    return f"judge/{job}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"


def pull_request(repo: Path, branch: str, base: str, title: str, body: str):
    """Open the pull request with gh. Returns (url or None, message).

    A pull request that could not be opened is a failed run, not a footnote: the
    whole point of the job is to put the work in front of the owner, and a
    branch nobody is told about is work nobody sees. Everything in `body` is the
    job's own text and the checked fields of a rating; no submitted text is
    passed on a command line.
    """
    done = subprocess.run(
        ["gh", "pr", "create", "--repo", remote(repo), "--base", base, "--head", branch,
         "--title", title, "--body-file", "-"],
        input=body, capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        return None, ("The branch was pushed but the pull request could not be opened: "
                      + done.stderr.strip())
    return done.stdout.strip(), done.stdout.strip()


def remote(repo: Path) -> str:
    url = git(repo, "remote", "get-url", "origin")
    match = re.search(r"[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    return match.group(1) if match else url
