"""Reading the queue, and writing down what was decided about each submission.

The queue is plain files written by intake on the droplet and pushed every six
hours to the private repository. These jobs run somewhere else entirely — a
laptop, or a scheduled GitHub Action — and reach the queue only through that
repository. They have no shell on the droplet, no login to it, and no
credential beyond the model API key and a repository key.

Email addresses are not here at all: intake writes them to contacts/ under the
same reference, which these jobs never read.
"""

import os
import re
from datetime import datetime, timezone
from pathlib import Path

REFERENCE = re.compile(r"SUB-[0-9]{8}-[0-9a-f]{10}")
STATUSES = ("waiting", "published", "rejected", "held", "merged")


class Submission:
    def __init__(self, path: Path):
        self.path = path
        text = path.read_text(encoding="utf-8")
        head, _, body = text.partition("\n\n")
        self.head = {}
        for line in head.splitlines():
            key, _, value = line.partition(":")
            self.head[key.strip()] = value.strip()
        self.body = body.strip()
        # The reference comes from the file name, which intake made, never from
        # anything inside the file.
        self.reference = path.stem
        if not REFERENCE.fullmatch(self.reference):
            raise ValueError(f"{path.name} is not a queue file name.")

    @property
    def kind(self):
        kind = self.head.get("kind", "")
        return kind if kind in ("approach", "problem", "proposal") else ""

    @property
    def status(self):
        return self.head.get("status", "")

    @property
    def problem(self):
        """The problem an approach answers. Intake has already checked that the
        file exists, and it is checked again here before anything is written."""
        match = re.search(r"^## Problem\n+(PROB-[0-9]{4})\s*$", self.body, re.M)
        return match.group(1) if match else ""

    def field(self, label):
        """One field's text, as intake wrote it.

        Intake drops the **Label** line where it would only repeat the section
        heading, so a field is looked for both ways.
        """
        for pattern in (rf"^\*\*{re.escape(label)}\*\*\n+(.*?)(?=\n\*\*|\n## |\Z)",
                        rf"^## {re.escape(label)}\n+(.*?)(?=\n\*\*|\n## |\Z)"):
            match = re.search(pattern, self.body, re.S | re.M)
            if match:
                return match.group(1).strip()
        return ""

    @property
    def credit(self):
        name = " ".join(self.field("Display name").split())[:120]
        return name or "credited to the model"

    def decided(self, status, note=""):
        """Rewrite the header in place. The body is never touched: it is
        evidence, and the private repository keeps its history."""
        if status not in STATUSES:
            raise ValueError(status)
        head = dict(self.head)
        head["status"] = status
        head["decided"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if note:
            head["note"] = " ".join(note.split())[:300]
        order = [k for k in self.head if k != "notice"] + ["decided", "note", "notice"]
        seen, lines = set(), []
        for key in order:
            if key in head and key not in seen:
                seen.add(key)
                lines.append(f"{key}: {head[key]}")
        text = "\n".join(lines) + "\n\n" + self.body + "\n"
        temporary = self.path.with_name("." + self.path.name)
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, self.path)
        self.head = head


#: What the screening job decides. A change proposal is not here: accepting or
#: rejecting one is the owner's alone, so no job screens, rates or decides it.
SCREENED = ("approach", "problem")


def waiting(settings, kinds=SCREENED):
    """Every submission of these kinds still waiting, oldest first."""
    folder = settings.queue
    if not settings.work.is_dir():
        raise SystemExit(
            f"No private repository at {settings.work}. Point --work at a checkout of it "
            "(see docs/JOBS.md)."
        )
    if not folder.is_dir():
        # An empty directory is not in git, so a private repository the droplet
        # has not yet pushed to has no queue/ at all. That is not an error: the
        # first run of a new install must be able to succeed and report that
        # there is nothing waiting.
        return []
    found = []
    for path in sorted(folder.glob("SUB-*.txt")):
        try:
            submission = Submission(path)
        except (ValueError, UnicodeDecodeError):
            continue
        if submission.status == "waiting" and submission.kind in kinds:
            found.append(submission)
    return found


def waiting_proposals(settings):
    """Change proposals waiting for the owner.

    They are listed, never decided. The daily run reports them so that a
    proposal cannot sit in the queue with nobody told, which is the whole point
    of having a feedback route at all.
    """
    return waiting(settings, kinds=("proposal",))


def record_decision(settings, submission, lines):
    """Write the decision to the private repository.

    Rejections are not published, so the reason lives here, where the owner and
    nobody else can read it. A rejected submitter who asks is answered from
    this file by hand.
    """
    folder = settings.decisions
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{submission.reference}.txt"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"--- {stamp}\n" + "".join(f"{line}\n" for line in lines))
    return path
