"""Rating one approach against one brief.

Both jobs use this, so the daily first rating and the monthly recheck are the
same measurement made by the same instructions. The judge is given the brief,
then the approach, and nothing else: not the submitter, not the model that
wrote it, and not any earlier rating of it.
"""

from judge import data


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
