"""The monthly job: rate every open approach again, with whatever model is
configured now, and keep every earlier rating.

The order matters. Rechecking runs from the top of the ranking down, so that if
the money runs out it runs out on the approaches that matter least. When it
runs out, the run stops and what is left is queued: next month takes the queue
first and the current month second. It never finishes on a cheaper model or a
shortened rubric, because a rating made under different instructions is not the
same measurement as the ones above it on the page.
"""

import json
from datetime import date

import build
from judge import content, data, rate
from judge.providers import ProviderError, load as load_provider
from judge.spend import Caller, Ledger, Paused, month_of

QUEUE_FILE = "recheck-queue.json"


def _state(settings):
    path = settings.state / QUEUE_FILE
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"pending": [], "oldest_month": None}


def _save_state(settings, state):
    settings.state.mkdir(parents=True, exist_ok=True)
    (settings.state / QUEUE_FILE).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def months_between(earlier: str, later: str) -> int:
    if not earlier:
        return 0
    a, b = [tuple(int(part) for part in value.split("-")[:2]) for value in (earlier, later)]
    return (b[0] - a[0]) * 12 + (b[1] - a[1])


def order(problems, pending):
    """Queued approaches first, in the order they were queued, then everything
    else from the top of the ranking down."""
    by_id = {a["id"]: a for p in problems.values() for a in p["approaches"]}
    ranked = sorted(
        (p for p in problems.values() if p["best"]),
        key=lambda p: (-build.rank_of(p["best"])[0], -build.rank_of(p["best"])[1], p["id"]),
    )
    sequence = [a["id"] for p in ranked for a in p["approaches"]]
    first = [i for i in pending if i in by_id]
    return [by_id[i] for i in first + [i for i in sequence if i not in set(first)]]


def _caller(settings, section, ledger, job):
    config = settings.section(section)
    return Caller(load_provider(config), ledger, job, config.get("max_output_tokens", 900),
                  config["model"], config.get("reasoning_tokens", 0))


def run(settings, limit=None, month=None, force=False):
    """Returns (report, files written, alert, failures).

    `force` rates an approach again even if it already has a rating dated this
    month. The only use is proving a new install works: a real key, a real
    token and a real pull request, without waiting for the first of next month.
    It costs what any rating costs and is counted against the ceiling like any
    other.
    """
    month = month or month_of()
    problems, _ = content.load_site(settings)
    ledger = Ledger(settings, month)
    judge = _caller(settings, "judge", ledger, "recheck")
    state = _state(settings)
    queued_from = state.get("oldest_month")

    todo = order(problems, state.get("pending", []))[: limit or None]
    report = [f"Monthly recheck for {month}. {len(todo)} approaches. {ledger.summary()}", ""]
    if state.get("pending"):
        report += [f"Taking {len(state['pending'])} approaches queued since "
                   f"{queued_from or 'an earlier month'} first.", ""]

    written, done, moved_lines, alert = [], [], [], None
    failures, skipped = [], []
    paused = None
    if force:
        report += ["Rating again whatever has already been rated this month, because the run "
                   "was asked to. This costs what a rating costs.", ""]
    for approach in todo:
        if not force and any(r.get("date", "").startswith(month)
                             for r in approach.get("ratings", [])):
            skipped.append(approach["id"])
            done.append(approach["id"])  # already rated this month
            continue
        problem = problems[approach["problem"]]
        try:
            answer, reply, flags = rate.rate(
                judge, settings, rate.brief_text(problems, problem), approach["body"],
                approach["id"]
            )
            previous = approach["ratings"][0] if approach.get("ratings") else {}
            moved = rate.why_moved(judge, settings, answer, previous, approach["id"]) \
                if answer["reject"] is None and previous else None
        except Paused as pause:
            paused = pause
            break
        except (ProviderError, data.BadAnswer) as error:
            failures.append(f"{approach['id']}: {error}")
            report.append(f"- {approach['id']}: not rated, the model could not be used "
                          f"({error}). It stays queued.")
            continue
        if answer["reject"]:
            # A published approach is not withdrawn by a recheck. The owner is
            # told and decides.
            report.append(f"- {approach['id']}: the judge would now reject this on "
                          f"{answer['reject']} — {answer['reject_reason']}. Left published; "
                          "the owner decides.")
            done.append(approach["id"])
            continue
        record = content.rating_record(answer, rate.judge_label(reply), moved)
        path = settings.content / "approaches" / f"{approach['id']}.txt"
        content.append_rating(path, record)
        written.append(path)
        done.append(approach["id"])
        line = f"- {approach['id']}: {answer['likelihood']} / {answer['impact']}"
        if previous and (previous.get("likelihood"), previous.get("impact")) != (
                answer["likelihood"], answer["impact"]):
            line += (f" (was {previous.get('likelihood')} / {previous.get('impact')})")
            moved_lines.append(f"- {approach['id']} moved: {moved}")
        if flags:
            line += " — flagged: " + ", ".join(sorted(flags))
        report.append(line)

    if settings.section("second_opinion").get("enabled") and not paused:
        report += ["", *_second_opinion(settings, ledger, problems, todo, written)]

    # An approach already rated this month is finished, not queued.
    settled = set(done) | set(skipped)
    pending = [a["id"] for a in todo if a["id"] not in settled]
    state = {
        "pending": pending,
        "oldest_month": (queued_from or month) if pending else None,
    }
    _save_state(settings, state)

    if paused:
        report += ["", f"PAUSED: {paused}",
                   f"{len(pending)} approaches are queued for next month, which takes them "
                   "first. No weaker model and no shortened rubric was used."]
    if pending:
        waited = months_between(state["oldest_month"], month)
        if waited >= int(settings.spend().get("alert_after_months", 3)):
            left = len(pending)
            cost = _estimated_clearing_cost(settings, ledger, problems, pending)
            alert = (f"ALERT FOR THE OWNER: {left} approaches have been queued for {waited} "
                     f"months. Clearing them would cost about ${cost:.2f} at current prices. "
                     "Either raise the ceiling for one month or accept older dates on the "
                     "page; do not lower the judge.")
            report += ["", alert]
    if skipped and not written and not paused:
        report += ["", f"NOTHING WAS RATED. {len(skipped)} approach(es) in range already have a "
                       f"rating dated {month}, and nothing else was due, so no model was called. "
                       "This run proves nothing about the API key, the repository token or the "
                       "pull request. To test those now, run it again with the “force” option, "
                       "which rates them again and costs what a rating costs."]
    elif skipped:
        report += ["", f"{len(skipped)} approach(es) were already rated this month and left "
                       "alone."]
    if judge.mismatches:
        report += ["", "The provider answered with a model other than the one asked for: "
                       + ", ".join(sorted(judge.mismatches))
                       + f". It was asked for {settings.section('judge')['model']}. Every rating "
                         "records the model that actually answered; check judge.toml's prices."]
    if failures:
        report += ["", f"{len(failures)} model call(s) failed. This run did NOT do what it was "
                       "asked to:", *[f"- {failure}" for failure in failures]]
    if moved_lines:
        report += ["", "Bands that moved:", *moved_lines]
    report += ["", f"Spent on this run: ${judge.cost:.4f}. {ledger.summary()}"]
    return report, written, alert, failures


def _second_opinion(settings, ledger, problems, todo, written):
    """A second company's model rates the top few approaches.

    Both ratings are kept on the page. A disagreement is never resolved by
    averaging and never by hand: it is shown, and it goes in the owner's report.
    """
    config = settings.section("second_opinion")
    caller = _caller(settings, "second_opinion", ledger, "second_opinion")
    lines = ["Second opinion:"]
    for approach in todo[: int(config.get("top_approaches", 5))]:
        path = settings.content / "approaches" / f"{approach['id']}.txt"
        try:
            answer, reply, _ = rate.rate(
                caller, settings,
                rate.brief_text(problems, problems[approach["problem"]]),
                approach["body"], approach["id"])
        except Paused as pause:
            lines.append(f"- stopped: {pause}")
            break
        except (ProviderError, data.BadAnswer) as error:
            lines.append(f"- {approach['id']}: no second opinion ({error}).")
            continue
        if answer["reject"]:
            lines.append(f"- {approach['id']}: the second model would reject this on "
                         f"{answer['reject']}. Left published; the owner decides.")
            continue
        record = content.rating_record(answer, f"second opinion · {rate.judge_label(reply)}")
        content.append_rating(path, record)
        if path not in written:
            written.append(path)
        first = build.LIKELIHOOD[approach["ratings"][0]["likelihood"]][1] \
            if approach.get("ratings") else 0
        gap = abs(build.LIKELIHOOD[answer["likelihood"]][1] - first)
        lines.append(f"- {approach['id']}: {answer['likelihood']} / {answer['impact']}"
                     + (f" — DISAGREES by {gap} bands with this month's rating; both are on "
                        "the page." if gap > 1 else ""))
    return lines


def _estimated_clearing_cost(settings, ledger, problems, pending):
    """What the backlog would cost at today's prices, for the owner's report."""
    by_id = {a["id"]: a for p in problems.values() for a in p["approaches"]}
    config = settings.section("judge")
    instructions = settings.prompt("judge")
    total = 0.0
    for identifier in pending:
        approach = by_id.get(identifier)
        if not approach:
            continue
        brief = problems[approach["problem"]]["body"]
        total += ledger.estimate(instructions, brief + approach["body"],
                                 config.get("max_output_tokens", 900), config["model"])
    return total


def body_for_pull_request(report, written, alert):
    return "\n".join([
        f"The monthly recheck, {date.today():%B %Y}. Every rating here was made by the judge's "
        "instructions as they stand in `judge/prompts/judge.txt`, blind to the approach's "
        "earlier ratings. Nothing was overwritten: each file keeps its whole rating history.",
        "",
        *([f"**{alert}**", ""] if alert else []),
        "## What it did",
        "",
        *report,
        "",
        "## Files",
        "",
        *([f"- `{path}`" for path in written] or ["(none)"]),
    ])
