"""Is this already on the site?

The index is one line per published approach — id, candidate, route, the claim
in a sentence — built here with no model call at all. The rubric asks for this
deliberately: comparing a new submission against a short index instead of the
full text of every approach is what keeps the check inside the budget.
"""

import re

MECHANISM_LIMIT = 220


def _bullet(body, label):
    match = re.search(rf"^-\s+\*\*{label}:\*\*\s*(.*?)(?=\n-\s+\*\*|\n\n|\Z)", body, re.S | re.M)
    return " ".join(match.group(1).split()) if match else ""


def section(body, heading):
    match = re.search(rf"^## {heading}\n+(.*?)(?=\n## |\Z)", body, re.S | re.M)
    return " ".join(match.group(1).split()) if match else ""


def line_for(approach) -> str:
    body = approach["body"]
    candidate = _bullet(body, "Name") or approach.get("title", "")
    route = _bullet(body, "Form")
    claim = section(body, "Claim")[:MECHANISM_LIMIT]
    return " | ".join([
        approach["id"],
        approach.get("problem", ""),
        f"candidate: {candidate}"[:200],
        f"route: {route}"[:200],
        f"claim: {claim}",
    ])


def index(problems, problem_id=None):
    """The index to compare against: the approaches on this problem first, then
    the ones on a parent or a dependency, then the rest. Short, so it stays
    cheap even when the site grows."""
    near, far = [], []
    related = set()
    if problem_id and problem_id in problems:
        p = problems[problem_id]
        related = {problem_id, p.get("parent", "")} | {
            d.strip() for d in (p.get("dependencies", "") or "").split(",") if d.strip()
        }
    for pid, p in problems.items():
        for approach in p["approaches"]:
            (near if pid in related else far).append(line_for(approach))
    return near + far


def known_ids(problems):
    return {a["id"] for p in problems.values() for a in p["approaches"]}
