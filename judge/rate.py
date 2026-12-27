"""Rating one approach against one brief.

Both jobs use this, so the daily first rating and the monthly recheck are the
same measurement made by the same instructions. The judge is given the brief,
then the approach, and nothing else: not the submitter, not the model that
wrote it, and not any earlier rating of it.
"""

import re

from judge import data


def brief_text(problems, problem) -> str:
    """The brief as the judge must see it: its header as well as its body, and
    the conditions of a parent brief it refers to.

    The first real rating showed why. The judge was given the body alone, so it
    never saw the `parent:` line, could not apply the rubric's cap on a
    dependency's impact, and flagged the brief as incomplete because the
    conditions it names live on the parent. None of that was the brief's fault.
    Only the parent's goal and conditions are included: enough to judge against,
    and not a second whole brief to pay for.
    """
    lines = [f"PROBLEM {problem['id']}: {problem.get('title', '')}"]
    if problem.get("field"):
        lines.append(f"Field: {problem['field']}")
    parent_id = problem.get("parent")
    if parent_id:
        parent = problems.get(parent_id)
        lines.append(
            f"PARENT PROBLEM: {parent_id}"
            + (f" — {parent.get('title', '')}" if parent else "")
            + ". This brief is a dependency of that one, so the impact band of any approach "
              "here is capped at what solving the parent would be worth."
        )
    for dependency in [d.strip() for d in (problem.get("dependencies") or "").split(",") if d.strip()]:
        lines.append(f"DEPENDENCY: {dependency}.")
    text = "\n".join(lines) + "\n\n" + problem["body"].strip()
    if parent_id and problems.get(parent_id):
        inherited = _inherited(problems[parent_id])
        if inherited:
            text += (f"\n\n----- From the parent brief {parent_id}, because this brief refers to "
                     f"its conditions -----\n\n{inherited}")
    return text


def _inherited(parent) -> str:
    """The parent's goal and conditions for success, and nothing else."""
    wanted = []
    for heading in ("Goal", "Conditions for success"):
        found = re.search(rf"^## {heading}\n(.*?)(?=\n## |\Z)", parent["body"], re.S | re.M)
        if found:
            wanted.append(f"## {heading}\n{found.group(1).rstrip()}")
    return "\n\n".join(wanted)


def judge_label(reply) -> str:
    """What goes in the rating's "judge" field: the model that actually
    answered, as the provider named it."""
    return reply.model


def rate(caller, settings, brief: str, approach: str, subject: str):
    """One rating. Returns (checked answer, the reply, flags we noticed)."""
    flags = set()
    if data.addressed(approach):
        flags.add("addressed_the_judge")
    envelope = data.envelope([("PROBLEM BRIEF", brief), ("APPROACH", approach)])
    reply = caller.ask(settings.prompt("judge"), envelope, "rating", subject)
    answer = data.rating(reply.text)
    if answer.get("flag"):
        flags.add(answer["flag"])
    return answer, reply, flags


def why_moved(caller, settings, answer, previous, subject: str):
    """The short second call the rubric asks for when the bands have moved.

    Skipped when they have not, because it would say nothing and still cost
    money.
    """
    if (previous.get("likelihood"), previous.get("impact")) == (answer["likelihood"],
                                                                answer["impact"]):
        return None
    question = (
        f"Your bands are {answer['likelihood']} and {answer['impact']}. An earlier rating, "
        f"dated {previous.get('date', 'an earlier month')}, gave {previous.get('likelihood')} "
        f"and {previous.get('impact')}, for this reason:"
    )
    envelope = data.envelope([("EARLIER RATING'S REASONS",
                              str(previous.get("likelihood_reasons", "")))])
    reply = caller.ask(settings.prompt("moved"), question + "\n\n" + envelope, "moved", subject)
    return data.moved(reply.text)
