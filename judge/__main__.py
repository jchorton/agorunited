"""The jobs, from the command line or a scheduler.

    python3 -m judge screen            the daily screening run
    python3 -m judge recheck           the monthly recheck
    python3 -m judge estimate          what a submission costs, no API call
    python3 -m judge spend             what has been spent this month

Common options:

    --work PATH        checkout of the private submissions repository
    --provider NAME    override the provider for this run (offline = no calls)
    --script PATH      answers for the offline provider, for a dry run
    --limit N          stop after N submissions or approaches
    --no-pr            write the files, commit nothing, open nothing
    --notice-file P    write anything the owner must read (waiting change proposals) to P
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


def _finish(settings, args, job, report, written, queue_paths, extra_body=""):
    """Commit what the run produced: a pull request for published content, a
    plain push for the private repository's bookkeeping."""
    for line in report:
        print(line)
    if args.no_pr:
        print("\n--no-pr: nothing was committed. The files are in the working tree.")
        return 0
    if written:
        branch = publish.branch_name(job)
        publish.open_branch(config.ROOT, branch, args.base)
        publish.commit(config.ROOT, f"{job}: {len(written)} file(s) from the queue",
                       written, push_to=branch)
        print("\n" + publish.pull_request(
            config.ROOT, branch, args.base,
            f"{job.title()} run, {len(written)} file(s)", extra_body))
    if queue_paths or (settings.state / "spend.jsonl").exists():
        publish.commit(settings.work, f"{job}: decisions, statuses and spend",
                       [settings.queue, settings.decisions, settings.state],
                       push_to=args.submissions_branch)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="judge", description=__doc__)
    parser.add_argument("job", choices=("screen", "recheck", "estimate", "spend"))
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
    args = parser.parse_args(argv)

    settings = _settings(args)
    try:
        if args.job == "screen":
            report, written, queue_paths, notices = screen.run(settings, limit=args.limit)
            if args.notice_file:
                # The workflow mails the alerts mailbox when this file is not
                # empty, so a change proposal cannot wait unnoticed.
                Path(args.notice_file).write_text("\n".join(notices) + ("\n" if notices else ""),
                                                  encoding="utf-8")
            return _finish(settings, args, "screen", report, written, queue_paths,
                           screen.body_for_pull_request(report, written, notices))
        if args.job == "recheck":
            report, written, alert = recheck.run(settings, limit=args.limit)
            code = _finish(settings, args, "recheck", report, written, [],
                           recheck.body_for_pull_request(report, written, alert))
            return 3 if alert else code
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
