"""Turning a screened submission into the plain text files the site is built
from, and appending a rating to one.

Numbers and file names are worked out here, from what is already in content/.
Nothing a submitter or a model wrote is ever used as a file name or a path.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import build

LETTERS = "abcdefghijklmnopqrstuvwxyz"
ADDRESS = re.compile(r"(?<!\bgit)@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def next_approach_id(content: Path, problem: str) -> str:
    """APPR-<problem number>-<next letter>."""
    number = problem.split("-")[1]
    taken = {p.stem.rsplit("-", 1)[1]
             for p in (content / "approaches").glob(f"APPR-{number}-*.txt")}
    for letter in LETTERS:
        if letter not in taken:
            return f"APPR-{number}-{letter}"
    raise SystemExit(f"{problem} already has 26 approaches; the owner should split the brief.")


def next_problem_id(content: Path) -> str:
    numbers = [int(p.stem.split("-")[1]) for p in (content / "problems").glob("PROB-[0-9]*.txt")]
    return f"PROB-{max(numbers, default=0) + 1:04d}"


def strip_contact(body: str) -> str:
    """The contact section is the submitter's, not the site's. The display name
    goes in the header; nothing else in it is published."""
    return re.sub(r"\n## Contact\n(?:.*?)(?=\n## |\Z)", "\n", "\n" + body, flags=re.S).strip()


def header(fields) -> str:
    return "".join(f"{key}: {value}\n" for key, value in fields.items() if value is not None)


def write_approach(content: Path, submission, problem: str, rating: dict, related=()) -> Path:
    """Write a new approach file, with its first rating already in it."""
    identifier = next_approach_id(content, problem)
    title = " ".join(submission.field("Name").split())[:160] or "Untitled candidate"
    body = strip_contact(submission.body)
    # The problem number is in the header, so the body does not repeat it.
    body = re.sub(r"^## Problem\n+PROB-[0-9]{4}\n*", "", body + "\n", flags=re.M).strip()
    if related:
        body += ("\n\n## Related approaches\n\nThe uniqueness check at intake linked this to "
                 + ", ".join(sorted(related))
                 + ". Two submitters arriving at the same candidate independently is "
                   "information, so the link is kept.\n")
    text = header({
        "id": identifier,
        "problem": problem,
        "title": title,
        "submitted": submission.head.get("received", "")[:10] or today(),
        "credit": submission.credit,
        "sample": "no",
    }) + "\n" + body + "\n\n" + ratings_block([rating]) + "\n"
    path = content / "approaches" / f"{identifier}.txt"
    refuse_addresses(text, path)
    path.write_text(text, encoding="utf-8")
    return path


def write_problem(content: Path, submission) -> Path:
    identifier = next_problem_id(content)
    title = " ".join(submission.field("Title").split())[:160] or "Untitled problem"
    body = strip_contact(submission.body)
    # The title and field are in the header, so they are not repeated in the body.
    body = re.sub(r"^## (Title|Field)\n+.*?(?=\n## |\Z)", "", "\n" + body,
                  flags=re.S | re.M).strip()
    relation = " ".join(submission.field("Parent or dependencies").split())
    parent = re.search(r"PROB-[0-9]{4}", relation) if relation.lower().startswith("parent") else None
    text = header({
        "id": identifier,
        "title": title,
        "field": " ".join(submission.field("Field").split())[:60] or "Unsorted",
        "status": "open",
        "parent": parent.group(0) if parent else None,
        "opened": submission.head.get("received", "")[:10] or today(),
        "sample": "no",
    }) + "\n" + body + "\n"
    path = content / "problems" / f"{identifier}.txt"
    refuse_addresses(text, path)
    path.write_text(text, encoding="utf-8")
    return path


def holds_address(text: str) -> bool:
    return bool(ADDRESS.search(text))


def refuse_addresses(text: str, path: Path) -> None:
    """The same check build.py makes, made before the file exists rather than
    after. An email address must never reach this public repository."""
    for number, line in enumerate(text.splitlines(), 1):
        if holds_address(line):
            raise SystemExit(
                f"{path.name}:{number} would publish what looks like an email address. "
                "Nothing was written. Hold this submission for the owner."
            )


# ---------------------------------------------------------------- ratings

def ratings_block(ratings) -> str:
    return "## Ratings\n\n```json\n" + json.dumps(ratings, indent=2, ensure_ascii=False) + "\n```"


def rating_record(rating: dict, judge: str, moved=None) -> dict:
    """One rating, in the order the published files use."""
    record = {
        "date": today(),
        "judge": judge,
        "likelihood": rating["likelihood"],
        "likelihood_reasons": rating["likelihood_reasons"],
        "impact": rating["impact"],
        "impact_reasons": rating["impact_reasons"],
        "biggest_lever": rating["biggest_lever"],
        "assumed": rating["assumed"],
    }
    if moved:
        record["moved"] = moved
    if rating.get("flag"):
        record["flag"] = rating["flag"]
    return record


def append_rating(path: Path, record: dict) -> None:
    """Put a new rating at the front and keep every earlier one.

    Nothing is ever overwritten. The site shows the current bands with the
    history under them, and the history is the point of the site.
    """
    text = path.read_text(encoding="utf-8")
    body, ratings = build.take_ratings(text)
    new = body.rstrip() + "\n\n" + ratings_block([record, *ratings]) + "\n"
    path.write_text(new, encoding="utf-8")


def approach_paths(content: Path):
    return sorted((content / "approaches").glob("APPR-*.txt"))


def load_site(settings):
    """Parse content/ with the site's own parser, so the jobs and the build can
    never read a file differently."""
    build.CONTENT = settings.content
    return build.load()
