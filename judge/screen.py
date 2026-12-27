"""The daily job: screen the queue, check for a duplicate, rate what is new.

For one submission, at most three model calls:

  1. the screen        — publish, reject or hold, on the rubric's grounds only
  2. the uniqueness check — against a one-line-per-approach index
  3. the first rating  — the judge's instructions, unchanged

A rejection or a hold stops after the first, so the money goes on submissions
that are actually published. Nothing here writes to the live site: the job
leaves text files on a branch and a pull request for the owner.
"""

from judge import content, data, publish, rate, submissions, uniqueness
from judge.providers import ProviderError, load as load_provider
from judge.spend import Caller, Ledger, Paused


def _caller(settings, section, ledger, job):
    config = settings.section(section)
    return Caller(load_provider(config), ledger, job, config.get("max_output_tokens", 800),
                  config["model"], config.get("reasoning_tokens", 0))


def problem_index(problems):
    return [f"{p['id']} | {p.get('title', '')} | goal: "
            f"{' '.join(uniqueness.section(p['body'], 'Goal').split())[:200]}"
            for p in problems.values()]


def run(settings, limit=None, dry_run=False):
    """Screen everything waiting.

    Returns (report, files written, queue files touched, notices, failures). A
    failure is a model call that could not be made or could not be read. The
    submission is held, never published and never rejected on a failure, and
    the run reports it as a failure so that a broken key cannot look like a
    quiet day.
    """
    problems, _ = content.load_site(settings)
    queue = submissions.waiting(settings)[: limit or None]
    ledger = Ledger(settings)
    screener = _caller(settings, "screen", ledger, "screen")
    judge = _caller(settings, "judge", ledger, "screen")

    report = [f"Screening run, {len(queue)} waiting. {ledger.summary()}", ""]
    written, touched_queue, paused, failures = [], [], False, []

    for submission in queue:
        lines, outcome = [f"{submission.reference} ({submission.kind})"], "held"
        try:
            outcome, detail, paths = _one(settings, problems, submission, screener, judge)
            lines += detail
            written += paths
        except Paused as pause:
            paused = True
            report += [f"- {submission.reference}: not screened. {pause}"]
            break
        except (ProviderError, data.BadAnswer) as error:
            # A model that cannot be reached, or that answered in the wrong
            # shape, is not a reason to publish or to reject anything.
            failures.append(f"{submission.reference}: {error}")
            outcome, lines = "held", lines + [f"held: the model could not be used ({error})"]
        submission.decided(outcome, lines[-1] if len(lines) > 1 else "")
        submissions.record_decision(settings, submission, lines)
        touched_queue.append(submission.path)
        report.append("- " + "; ".join(lines))

    mismatches = screener.mismatches | judge.mismatches
    if mismatches:
        report += ["", "The provider answered with a model other than the one asked for: "
                       + ", ".join(sorted(mismatches)) + ". Check judge.toml's prices."]
    if failures:
        report += ["", f"{len(failures)} model call(s) failed, and those submissions are held, "
                       "not published and not rejected:",
                   *[f"- {failure}" for failure in failures]]
    notices = proposals_waiting(settings)
    if notices:
        report += ["", *notices]
    report += ["", f"Spent on this run: ${screener.cost + judge.cost:.4f}. {ledger.summary()}"]
    if paused:
        report += ["", "The month's ceiling stopped this run. The rest of the queue stays "
                       "waiting and the next run takes it first. No weaker model was used."]
    return report, written, touched_queue, notices, failures


def proposals_waiting(settings):
    """List change proposals in the queue, without deciding anything.

    No model is asked about them and no status is changed: accepting or
    rejecting a change proposal is the owner's alone. The job's one job here is
    to make sure he knows one has arrived. Titles are a stranger's text, so
    they are cleaned, kept to one line and quoted.
    """
    found = submissions.waiting_proposals(settings)
    if not found:
        return []
    lines = [f"CHANGE PROPOSALS WAITING FOR THE OWNER: {len(found)}. Nothing has been decided, "
             "screened or rated. Read them in the private repository's queue/ and answer with a "
             "numbered file in content/proposals/."]
    for proposal in found:
        title = " ".join(data.clean(proposal.field("Title")).split())[:120] or "(no title)"
        flag = " [addresses whoever reads it; read it carefully]" \
            if data.addressed(proposal.body) else ""
        lines.append(f"- {proposal.reference}, received "
                     f"{proposal.head.get('received', 'unknown')}: “{title}”{flag}")
    return lines


def _one(settings, problems, submission, screener, judge):
    """Screen, check and rate one submission. Returns (status, lines, paths)."""
    lines, paths = [], []
    if content.holds_address(submission.body):
        # It could never be written to the public repository, so stop before
        # paying for a call. Raising later would end the whole run, every day.
        return "held", ["held for the owner: the text holds what looks like an email address"], paths
    body = data.strip_identity(submission.body)
    flags = {"addressed_the_judge"} if data.addressed(submission.body) else set()

    kind = ("This submission is a PROBLEM BRIEF: a problem to be published for others to work "
            "on. It proposes no candidate, so the no_candidate ground does not apply."
            if submission.kind == "problem" else
            "This submission is an APPROACH: a proposed answer to a problem already on the site.")
    answer = data.screening(
        screener.ask(settings.prompt("screen"),
                     kind + "\n\n" + data.envelope([("SUBMISSION", body)]),
                     "screen", submission.reference).text
    )
    if answer.get("flag"):
        flags.add(answer["flag"])
    if answer["decision"] == "reject":
        return "rejected", [f"rejected on {answer['ground']}: {answer['reason']}",
                            f"would fix: {answer['would_fix']}" if answer["would_fix"] else
                            "nothing stated would fix it"], paths
    if answer["decision"] == "hold":
        return "held", [f"held for the owner: {answer['reason']}"], paths
    lines.append("passed the screen")

    problem = submission.problem if submission.kind == "approach" else ""
    if submission.kind == "approach" and problem not in problems:
        return "held", lines + [f"held: it names {problem or 'no problem'}, which is not in "
                                "content/problems."], paths

    # ---- uniqueness
    if submission.kind == "approach":
        lines_index = uniqueness.index(problems, problem)
        known = uniqueness.known_ids(problems)
    else:
        lines_index = problem_index(problems)
        known = set(problems)
    found = data.uniqueness(
        screener.ask(settings.prompt("uniqueness"),
                     data.envelope([("INDEX OF WHAT IS ALREADY PUBLISHED",
                                     "\n".join(lines_index) or "(nothing yet)"),
                                    ("NEW SUBMISSION", body)]),
                     "uniqueness", submission.reference).text,
        known,
    ) if lines_index else {"finding": "new", "related": [], "reason": "nothing published yet",
                           "adds": None, "flag": None}
    if found.get("flag"):
        flags.add(found["flag"])
    lines.append(f"uniqueness: {found['finding']}"
                 + (f" of {', '.join(found['related'])}" if found["related"] else "")
                 + f" — {found['reason']}")

    if found["finding"] in ("duplicate", "adds_to") and found["related"]:
        # Not published separately, not deleted, and the submitter is credited
        # on the approach it duplicates. The owner folds in anything it adds.
        return "merged", lines + ["linked to an existing approach; nothing new published"], paths

    if flags:
        # A submission that talks to the judge is rated, as the rubric says, but
        # it is not published without a person looking at it.
        lines.append("flagged: " + ", ".join(sorted(flags)))

    if submission.kind == "problem":
        if flags:
            return "held", lines + ["held for the owner because it is flagged"], paths
        paths.append(content.write_problem(settings.content, submission))
        return "published", lines + [f"written as {paths[-1].stem}"], paths

    # ---- first rating
    brief = rate.brief_text(problems, problems[problem])
    rating, reply, more = rate.rate(judge, settings, brief, body, submission.reference)
    flags |= more
    if rating["reject"]:
        return "rejected", lines + [f"the judge rejected it on {rating['reject']}: "
                                    f"{rating['reject_reason']}"], paths
    if flags:
        return "held", lines + [f"rated {rating['likelihood']} / {rating['impact']} but held "
                                "for the owner: " + ", ".join(sorted(flags))], paths
    record = content.rating_record(rating, rate.judge_label(reply))
    paths.append(content.write_approach(settings.content, submission, problem, record,
                                        found["related"]))
    return "published", lines + [f"written as {paths[-1].stem}, rated {rating['likelihood']} / "
                                 f"{rating['impact']}"], paths


def body_for_pull_request(report, written, notices=()):
    return "\n".join([
        "The daily screening run. Every file here came from the submission queue, was screened "
        "on the rubric's grounds, checked against what is already published, and rated by the "
        "judge's instructions as they stand in `judge/prompts/judge.txt`.",
        "",
        "Nothing is public until this is merged.",
        "",
        "## What it did",
        "",
        *report,
        "",
        *(["## Change proposals", "", *notices, ""] if notices else []),
        "## Files",
        "",
        *([f"- `{path}`" for path in written] or ["(none)"]),
    ])
