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

    def estimate(self, instructions: str, data: str, max_output_tokens: int, model: str,
                 reasoning_tokens: int = 0) -> float:
        """The most one call could cost: every input token at full price, every
        output token the model is allowed, plus the thinking expected of a
        reasoning model, which xAI bills as output and does not count against
        the answer's cap. Four characters to a token is the usual rough rule and
        it errs high on prose, which is the safe direction for a ceiling."""
        input_tokens = (len(instructions) + len(data)) // 4 + 16
        return self.settings.cost(input_tokens, max_output_tokens + reasoning_tokens, 0, model)

    def afford(self, estimated: float) -> None:
        reserve = float(self.spend.get("reserve", 0))
        if self.spent() + estimated + reserve > self.ceiling():
            raise Paused(self.spent(), self.ceiling(), estimated)

    def record_unknown(self, job: str, purpose: str, estimated: float, model: str,
                       subject: str, reason: str) -> float:
        """Charge a call whose outcome the job never learned.

        A request that timed out may have been served and billed in full: the
        provider knows and the job does not. Leaving it at nothing would let a
        run of failures walk past the ceiling, so it is charged at the worst
        case it was checked against and marked as an estimate. The real figure
        is on the provider's own invoice.
        """
        line = {
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "month": self.month,
            "job": job,
            "purpose": purpose,
            "subject": subject,
            "model": model,
            "outcome": "unknown",
            "cost": round(estimated, 6),
            "cost_is_an_estimate": True,
            "reason": reason[:300],
        }
        self.lines.append(line)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return estimated

    def record(self, job: str, purpose: str, reply, subject: str = "", asked_for=None) -> float:
        """Append one call to the ledger and return what it cost.

        `asked_for` is the model the job meant to call. The provider may answer
        with a longer name for the same model, and the price is looked up after
        the money is spent, so the ledger says which price was applied.
        """
        priced_as = self.settings.price_key(reply.model, asked_for)
        billed = getattr(reply, "billed_usd", None)
        # xAI states the exact charge for each request. Where a provider does
        # that, its figure beats any arithmetic of ours over a price table that
        # can go stale.
        cost = float(billed) if billed is not None else self.settings.cost(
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
            "priced_as": "the provider's own figure" if billed is not None else priced_as,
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
        mine = [line for line in self.lines if str(line.get("month")) == self.month]
        unknown = sum(1 for line in mine if line.get("outcome") == "unknown")
        note = (f" {unknown} of them timed out or failed and are charged at their worst case, "
                "so the real figure is lower." if unknown else "")
        return (f"{self.month}: ${spent:.2f} of ${ceiling:.2f} spent over {len(mine)} calls, "
                f"${max(ceiling - spent, 0):.2f} left.{note}")


class Caller:
    """A provider plus the ledger: the only way the jobs make a paid call.

    Going through here means no call can be made without being checked against
    the ceiling first and written down afterwards.
    """

    def __init__(self, adapter, ledger: Ledger, job: str, max_output_tokens: int, model: str,
                 reasoning_tokens: int = 0):
        self.adapter, self.ledger, self.job = adapter, ledger, job
        self.settings = ledger.settings
        self.max_output_tokens, self.model = max_output_tokens, model
        self.reasoning_tokens = reasoning_tokens
        self.cost = 0.0
        self.mismatches = set()

    def ask(self, instructions: str, data: str, purpose: str, subject: str = ""):
        worst_case = self.ledger.estimate(instructions, data, self.max_output_tokens,
                                          self.model, self.reasoning_tokens)
        self.ledger.afford(worst_case)
        try:
            reply = self.adapter.complete(instructions, data, self.max_output_tokens)
        except Exception as error:
            # The provider may have served and billed this. Charge it rather
            # than pretend it was free; the run fails either way.
            if self.ledger.spend.get("charge_unknown_calls", True):
                self.cost += self.ledger.record_unknown(
                    self.job, purpose, worst_case, self.model, subject, str(error))
            raise
        self.cost += self.ledger.record(self.job, purpose, reply, subject, asked_for=self.model)
        if self.settings_mismatch(reply):
            self.mismatches.add(reply.model)
        return reply

    def settings_mismatch(self, reply) -> bool:
        """Whether the provider answered with a model other than the one asked
        for. Worth saying in the report: it changes what a rating means."""
        return bool(reply.model) and reply.model != self.model
