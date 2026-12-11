#!/usr/bin/env python3
"""Preview or append dated activity commits in selected GitHub repositories."""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


SUBJECT_PREFIX = "Record repository activity for "


def run(*args, cwd=None, env=None):
    return subprocess.run(args, cwd=cwd, env=env, check=True, text=True,
                          stdout=subprocess.PIPE).stdout.strip()


def github(endpoint):
    return json.loads(run("gh", "api", "--hostname", "github.com", endpoint))


def git(*args, cwd=None, env=None):
    return run("git", "-c", "credential.helper=",
               "-c", "credential.helper=!gh auth git-credential",
               *args, cwd=cwd, env=env)


def target(value):
    repo, separator, day = value.partition("=")
    if not separator or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo):
        raise argparse.ArgumentTypeError("expected OWNER/REPO=YYYY-MM-DD")
    if repo.rsplit("/", 1)[1] in {".", ".."} or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise argparse.ArgumentTypeError("expected OWNER/REPO=YYYY-MM-DD")
    try:
        day = date.fromisoformat(day)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a valid calendar date") from exc
    if day > datetime.now(timezone.utc).date():
        raise argparse.ArgumentTypeError("date must be today or earlier in UTC")
    return repo, day


def plan_repositories(account, targets):
    plans = {}
    for repo, day in targets:
        if repo.split("/", 1)[0].lower() != account.lower():
            raise ValueError(f"{repo} is outside the authenticated account")
        key = repo.lower()
        if key not in plans:
            info = github(f"repos/{repo}")
            if info["full_name"].lower() != key:
                raise ValueError(f"{repo} resolves to {info['full_name']}")
            if info["fork"] or info["archived"] or info["disabled"]:
                raise ValueError(f"{repo} must be an active, non-fork repository")
            if not info.get("permissions", {}).get("push"):
                raise ValueError(f"the authenticated account lacks push access to {repo}")
            plans[key] = (info["full_name"], info["default_branch"], set())
        plans[key][2].add(day)
    return plans.values()


def process_repo(repo, branch, days, account, email, apply):
    url = f"https://github.com/{repo}.git"
    with TemporaryDirectory(prefix="protolab-") as temporary:
        path = Path(temporary) / "repository.git"
        git("clone", "--quiet", "--bare", "--single-branch", "--no-tags",
            "--branch", branch, "--", url, str(path))
        parent = git("rev-parse", "HEAD", cwd=path)
        tree = git("rev-parse", "HEAD^{tree}", cwd=path)
        entries = git("log", "--format=%ae%x09%s", "--fixed-strings",
                      f"--grep={SUBJECT_PREFIX}", cwd=path)
        existing = set(entries.splitlines())
        new_commits = 0
        for day in sorted(days):
            subject = f"{SUBJECT_PREFIX}{day}"
            if f"{email}\t{subject}" in existing:
                print(f"{repo} {branch} {day} already recorded", flush=True)
                continue
            print(f"{repo} {branch} {day} {'creating' if apply else 'would create'}",
                  flush=True)
            if apply:
                timestamp = f"{day}T00:00:00+00:00"
                env = dict(os.environ, GIT_AUTHOR_NAME=account, GIT_AUTHOR_EMAIL=email,
                           GIT_AUTHOR_DATE=timestamp, GIT_COMMITTER_NAME=account,
                           GIT_COMMITTER_EMAIL=email, GIT_COMMITTER_DATE=timestamp)
                parent = git("commit-tree", tree, "-p", parent, "-m", subject,
                             cwd=path, env=env)
                new_commits += 1
        if new_commits:
            git("push", "origin", f"{parent}:refs/heads/{branch}", cwd=path)
            print(f"{repo} pushed {new_commits} commit(s)", flush=True)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Requires Git, GitHub CLI, and gh auth login for github.com. "
               "Repeat --target to select repositories and UTC dates. "
               "Example: python3 contribute.py --target soul-abhi/example=2026-12-10",
    )
    parser.add_argument("--target", type=target, action="append", required=True,
                        metavar="OWNER/REPO=YYYY-MM-DD")
    parser.add_argument("--account", default="soul-abhi", help="expected GitHub login")
    parser.add_argument("--apply", action="store_true", help="create and push the previewed commits")
    args = parser.parse_args()

    try:
        user = github("user")
        account = user["login"]
        if account.lower() != args.account.lower():
            raise ValueError(f"GitHub CLI is signed in as {account}, expected {args.account}")
        email = f"{user['id']}+{account}@users.noreply.github.com"
        plans = plan_repositories(account, args.target)
        print(f"Git identity: {account} <{email}>", flush=True)
        failures = []
        for repo, branch, days in plans:
            try:
                process_repo(repo, branch, days, account, email, args.apply)
            except subprocess.CalledProcessError as error:
                failures.append(repo)
                print(f"{repo}: {error.cmd[0]} exited with status {error.returncode}",
                      file=sys.stderr)
        if failures:
            return 1
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
