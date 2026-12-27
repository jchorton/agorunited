"""What has been spent, and the ceiling the job stops at.

xAI documents no per-key spending cap, so the job counts its own money. Every
call is written to an append-only ledger in the private repository, and the
remaining budget is checked BEFORE each call against the worst case that call
could cost. A job that cannot afford its next call stops and queues what is
left. It never finishes a run on a cheaper model or a shorter rubric: a rating
made under different instructions is not the same measurement, and the rating
history is the one thing on this site that has to stay trustworthy.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class Paused(Exception):
    """The ceiling was reached. What is left belongs in the queue."""

    def __init__(self, spent, ceiling, needed):
        super().__init__(
            f"${spent:.2f} of the ${ceiling:.2f} month has been spent and the next call "
            f"could cost ${needed:.2f}. Stopping, not degrading."
        )
        self.spent, self.ceiling, self.needed = spent, ceiling, needed


def month_of(when=None) -> str:
    return (when or datetime.now(timezone.utc)).strftime("%Y-%m")


class Ledger:
    def __init__(self, settings, month=None):
        self.settings = settings
        self.month = month or month_of()
        self.path = settings.state / "spend.jsonl"
        self.spend = settings.spend()
        self.lines = self._read()

    def _read(self):
        if not self.path.is_file():
            return []
        lines = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if raw:
                lines.append(json.loads(raw))
        return lines

    # ------------------------------------------------------------ totals

    def spent(self, month=None) -> float:
        month = month or self.month
        return sum(float(line.get("cost", 0)) for line in self.lines
                   if str(line.get("month")) == month)

    def ceiling(self) -> float:
        return float(self.spend.get("monthly_ceiling", 0))

    def remaining(self) -> float:
        return self.ceiling() - self.spent()

    # ------------------------------------------------------------ spending

    def estimate(self, instructions: str, data: str, max_output_tokens: int, model: str) -> float:
        """The most one call could cost: every input token at full price, every
        output token the model is allowed. Four characters to a token is the
        usual rough rule and it errs high on prose, which is the safe direction
        for a ceiling."""
        input_tokens = (len(instructions) + len(data)) // 4 + 16
        return self.settings.cost(input_tokens, max_output_tokens, 0, model)

    def afford(self, estimated: float) -> None:
        reserve = float(self.spend.get("reserve", 0))
        if self.spent() + estimated + reserve > self.ceiling():
            raise Paused(self.spent(), self.ceiling(), estimated)

    def record(self, job: str, purpose: str, reply, subject: str = "", asked_for=None) -> float:
        """Append one call to the ledger and return what it cost.

        `asked_for` is the model the job meant to call. The provider may answer
        with a longer name for the same model, and the price is looked up after
        the money is spent, so the ledger says which price was applied.
        """
        priced_as = self.settings.price_key(reply.model, asked_for)
        cost = self.settings.cost(
            reply.input_tokens, reply.output_tokens, reply.cached_input_tokens, reply.model,
            asked_for,
        )
        line = {
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "month": self.month,
            "job": job,
            "purpose": purpose,
            "subject": subject,
            "model": reply.model,
            "priced_as": priced_as,
            "input_tokens": reply.input_tokens,
            "cached_input_tokens": reply.cached_input_tokens,
            "output_tokens": reply.output_tokens,
            "cost": round(cost, 6),
        }
        self.lines.append(line)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return cost

    # ------------------------------------------------------------ reporting

    def summary(self) -> str:
        spent, ceiling = self.spent(), self.ceiling()
        calls = sum(1 for line in self.lines if str(line.get("month")) == self.month)
        return (f"{self.month}: ${spent:.2f} of ${ceiling:.2f} spent over {calls} calls, "
                f"${max(ceiling - spent, 0):.2f} left.")


class Caller:
    """A provider plus the ledger: the only way the jobs make a paid call.

    Going through here means no call can be made without being checked against
    the ceiling first and written down afterwards.
    """

    def __init__(self, adapter, ledger: Ledger, job: str, max_output_tokens: int, model: str):
        self.adapter, self.ledger, self.job = adapter, ledger, job
        self.settings = ledger.settings
        self.max_output_tokens, self.model = max_output_tokens, model
        self.cost = 0.0
        self.mismatches = set()

    def ask(self, instructions: str, data: str, purpose: str, subject: str = ""):
        self.ledger.afford(
            self.ledger.estimate(instructions, data, self.max_output_tokens, self.model)
        )
        reply = self.adapter.complete(instructions, data, self.max_output_tokens)
        self.cost += self.ledger.record(self.job, purpose, reply, subject, asked_for=self.model)
        if self.settings_mismatch(reply):
            self.mismatches.add(reply.model)
        return reply

    def settings_mismatch(self, reply) -> bool:
        """Whether the provider answered with a model other than the one asked
        for. Worth saying in the report: it changes what a rating means."""
        return bool(reply.model) and reply.model != self.model
