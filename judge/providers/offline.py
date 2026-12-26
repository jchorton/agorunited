"""A provider that calls nobody.

Two uses. The tests run the whole job against it, so the test suite needs no key
and spends nothing. And `--provider offline` is a dry run: it exercises the
screening, uniqueness, file writing and spend arithmetic end to end without
touching a paid API, which is how to check a change before letting it loose on
the real queue.

It answers from a script: judge/offline-replies.json, a list of JSON objects
handed out in order. With no script it answers with a refusal, so a job
accidentally left on this provider cannot publish anything.
"""

import json
from pathlib import Path

from judge.providers import Adapter as Base, Reply

SCRIPT = Path(__file__).resolve().parent.parent / "offline-replies.json"


class Adapter(Base):
    name = "offline"

    #: One script per file, shared by every adapter reading it, so that a run
    #: with a screening model and a judging model hands out the answers in the
    #: order the run actually asks for them.
    scripts: dict = {}

    def __init__(self, settings):
        super().__init__(settings)
        path = Path(settings.get("script") or SCRIPT)
        key = str(path)
        if key not in self.scripts:
            self.scripts[key] = (json.loads(path.read_text(encoding="utf-8"))
                                 if path.is_file() else [])
        self.replies = self.scripts[key]
        self.calls = []

    def complete(self, instructions, data, max_output_tokens):
        self.calls.append((instructions, data))
        if self.replies:
            text = json.dumps(self.replies.pop(0))
        else:
            text = json.dumps(
                {
                    "reject": "prohibited_content",
                    "reject_reason": "The offline provider has no scripted answer left, so "
                    "nothing is published.",
                    "would_fix": None,
                }
            )
        # Token counts are estimated the way spend.py estimates them, so a dry
        # run reports roughly what the real run would cost.
        return Reply(
            text=text,
            input_tokens=(len(instructions) + len(data)) // 4,
            output_tokens=len(text) // 4,
            cached_input_tokens=0,
            model=self.settings.get("model", "offline"),
        )
