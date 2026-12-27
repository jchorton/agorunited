"""The jobs, from the command line or a scheduler.

    python3 -m judge screen            the daily screening run
    python3 -m judge recheck           the monthly recheck
    python3 -m judge check             is the key, the model and the token working?
    python3 -m judge estimate          what a submission costs, no API call
    python3 -m judge spend             what has been spent this month

Common options:

    --work PATH        checkout of the private submissions repository
    --provider NAME    override the provider for this run (offline = no calls)
    --script PATH      answers for the offline provider, for a dry run
    --limit N          stop after N submissions or approaches
    --force            recheck only: rate again even if already rated this month
    --no-pr            write the files, commit nothing, open nothing
    --notice-file P    write anything the owner must read (waiting change proposals) to P
    --pr-file P        write the pull request's address and what is in it to P, if one is opened
"""

import argparse
import sys
from pathlib import Path

from judge import config, publish, recheck, screen
from judge.providers import ProviderError
from judge.spend import Ledger


def _settings(args):
    overrides = []
    if args.provider:
        for section in ("judge", "screen", "second_opinion"):
            overrides.append((section, "provider", args.provider))
            if args.provider == "offline":
                overrides.append((section, "model", "offline"))
    if args.script:
        for section in ("judge", "screen", "second_opinion"):
            overrides.append((section, "script", args.script))
    if args.ceiling is not None:
        overrides.append(("spend", "monthly_ceiling", args.ceiling))
    return config.load(path=args.config, work=args.work, overrides=overrides)


def _bookkeeping(settings, args, job):
    """Commit the private repository's record of what happened: the queue's
    statuses, the decision records and the spend ledger.

    This runs before anything else a run might do, and its failure is loud. An
    unrecorded spend is invisible to the ceiling, which is the one guard the
    owner has against a runaway bill, so it must not be lost to a failure
    somewhere further down.
    """
    try:
        publish.commit(settings.work, f"{job}: decisions, statuses and spend",
                       [settings.queue, settings.decisions, settings.state],
                       push_to=args.submissions_branch)
        return True
    except SystemExit as error:
        ledger = Ledger(settings)
        print(
            "\nTHE RECORD OF THIS RUN COULD NOT BE SAVED. What it spent is on this machine "
            f"only, at {settings.state / 'spend.jsonl'}, and the next run will not see it.\n"
            f"{ledger.summary()}\n"
            f"The reason: {error}",
            file=sys.stderr,
        )
        return False


def pull_request_notice(job, url, written) -> str:
    """The two lines the workflow mails to the owner: where the pull request is
    and what is in it. File names only, which the job chose itself, so nothing a
    stranger typed ends up in the message."""
    names = sorted(Path(p).stem for p in written)
    listed = ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "")
    what = "Rated again" if job == "recheck" else "Added or updated from the queue"
    return f"{url}\n{what}: {listed}.\n"


def _finish(settings, args, job, report, written, queue_paths, extra_body="", failures=()):
    """Commit what the run produced: the bookkeeping first, then a pull request
    for published content.

    Only then does a failure set the exit code, so that a green run means the
    run did what it was asked to.
    """
    for line in report:
        print(line)
    if args.no_pr:
        print("\n--no-pr: nothing was committed. The files are in the working tree.")
        return 2 if failures else 0

    recorded = _bookkeeping(settings, args, job)

    opened = True
    if written:
        branch = publish.branch_name(job)
        publish.open_branch(config.ROOT, branch, args.base)
        publish.commit(config.ROOT, f"{job}: {len(written)} file(s) from the queue",
                       written, push_to=branch)
        url, message = publish.pull_request(
            config.ROOT, branch, args.base,
            f"{job.title()} run, {len(written)} file(s)", extra_body)
        print("\n" + message)
        opened = url is not None
        if opened and args.pr_file:
            # GitHub does not notify the owner: the pull request is opened with
            # the owner's own token, so it counts as their own action. The
            # workflow mails the alerts mailbox when this file exists.
            Path(args.pr_file).write_text(pull_request_notice(job, url, written),
                                          encoding="utf-8")

    if failures:
        print(f"\n{len(failures)} model call(s) failed. The run is reported as failed.",
              file=sys.stderr)
        return 2
    if not recorded:
        return 2
    if not opened:
        print("\nThe work was committed and pushed but no pull request was opened, so nobody "
              "has been told about it. The run is reported as failed.", file=sys.stderr)
        return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="judge", description=__doc__)
    parser.add_argument("job", choices=("screen", "recheck", "estimate", "spend", "check"))
    parser.add_argument("--config")
    parser.add_argument("--work")
    parser.add_argument("--provider")
    parser.add_argument("--ceiling", type=float)
    parser.add_argument("--script", help="answers for the offline provider, for a dry run")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--base", default="main", help="branch the pull request is opened against")
    parser.add_argument("--submissions-branch", default="main")
    parser.add_argument("--no-pr", action="store_true")
    parser.add_argument("--notice-file", help="write anything the owner must read to this file")
    parser.add_argument("--pr-file",
                        help="write the address and contents of an opened pull request to this file")
    parser.add_argument("--force", action="store_true",
                        help="recheck: rate again even if rated this month, to test a new install")
    args = parser.parse_args(argv)

    settings = _settings(args)
    try:
        if args.job == "screen":
            report, written, queue_paths, notices, failures = screen.run(settings,
                                                                          limit=args.limit)
            if args.notice_file:
                # The workflow mails the alerts mailbox when this file is not
                # empty, so a change proposal cannot wait unnoticed.
                Path(args.notice_file).write_text("\n".join(notices) + ("\n" if notices else ""),
                                                  encoding="utf-8")
            return _finish(settings, args, "screen", report, written, queue_paths,
                           screen.body_for_pull_request(report, written, notices),
                           failures=failures)
        if args.job == "recheck":
            report, written, alert, failures = recheck.run(settings, limit=args.limit,
                                                            force=args.force)
            code = _finish(settings, args, "recheck", report, written, [],
                           recheck.body_for_pull_request(report, written, alert),
                           failures=failures)
            return code or (3 if alert else 0)
        if args.job == "check":
            from judge import check
            report, passed = check.run(settings)
            for line in report:
                print(line)
            return 0 if passed else 2
        if args.job == "spend":
            print(Ledger(settings).summary())
            return 0
        from judge import estimate
        print(estimate.report(settings))
        return 0
    except ProviderError as error:
        print(f"The model could not be used: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
