"""What a submission costs, worked out from the real files, with no API call.

Run `python3 -m judge estimate` after changing a prompt, a model or a price.
The arithmetic is the ledger's own, so the figures here are the figures the
ceiling is enforced with.
"""

from judge import content, data, rate, uniqueness
from judge.spend import Ledger

#: Visible answer lengths seen in practice. A reasoning model's thinking is
#: billed as output on top of these, and judge.toml's reasoning_tokens is the
#: assumption used here until a real run measures it.
TYPICAL_ANSWER = {"screen": 140, "uniqueness": 120, "rating": 420, "moved": 60}


def tokens(text: str) -> int:
    return len(text) // 4 + 16


def _example(settings):
    """The longest approach on the site and its brief: a fair worst case,
    because a submission is capped at 1,500 words plus its identifier."""
    problems, approaches = content.load_site(settings)
    approach = max(approaches, key=lambda a: len(a["body"]))
    return problems, approach, problems[approach["problem"]]


def report(settings) -> str:
    problems, approach, problem = _example(settings)
    ledger = Ledger(settings)
    judge, screen = settings.section("judge"), settings.section("screen")
    body = data.strip_identity(approach["body"])
    brief = rate.brief_text(problems, problem)
    index = "\n".join(uniqueness.index(problems, approach["problem"]))

    calls = [
        ("screen", screen, settings.prompt("screen"), data.envelope([("SUBMISSION", body)])),
        ("uniqueness", screen, settings.prompt("uniqueness"),
         data.envelope([("INDEX", index), ("NEW SUBMISSION", body)])),
        ("rating", judge, settings.prompt("judge"),
         data.envelope([("PROBLEM BRIEF", brief), ("APPROACH", body)])),
        ("moved", judge, settings.prompt("moved"), data.envelope([("EARLIER REASONS", brief[:800])])),
    ]

    lines = [
        f"Measured against {approach['id']} ({len(approach['body'].split()):,} words) on "
        f"{problem['id']} ({len(brief.split()):,} words) — the longest pair on the site.",
        "",
        "Output includes the model's thinking, which is billed as output. The figure comes "
        "from judge.toml's reasoning_tokens and is an assumption until a run measures it.",
        "",
        f"{'call':<12}{'model':<16}{'in':>8}{'out':>7}{'cost':>10}",
    ]
    totals = {}
    for name, section, instructions, payload in calls:
        model = section["model"]
        input_tokens = tokens(instructions) + tokens(payload)
        thinking = int(section.get("reasoning_tokens", 0))
        output = TYPICAL_ANSWER[name] + (thinking if name != "moved" else thinking // 4)
        cost = settings.cost(input_tokens, output, 0, model)
        totals[name] = cost
        lines.append(f"{name:<12}{model:<16}{input_tokens:>8,}{output:>7,}{cost:>10.4f}")

    published = totals["screen"] + totals["uniqueness"] + totals["rating"]
    rejected = totals["screen"]
    recheck = totals["rating"] + totals["moved"]
    ceiling = ledger.ceiling()
    lines += [
        "",
        f"One submission screened and rejected or held: ${rejected:.4f}",
        f"One submission screened, checked and rated:   ${published:.4f}",
        f"One monthly recheck of one approach:          ${recheck:.4f}",
        "",
    ]
    if published and recheck:
        lines += [
            f"At ${ceiling:.2f} a month, that is about {int(ceiling / published):,} published "
            f"submissions, or {int(ceiling / recheck):,} rechecks, or a mix.",
            f"$7.00 of credit covers about {int(7 / published):,} published submissions.",
        ]
    else:
        lines.append("The configured models cost nothing, so there is nothing to divide.")
    lines += ["", ledger.summary()]
    return "\n".join(lines)
