"""Settings, paths, and the one place that knows what a token costs."""

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = Path(__file__).resolve().parent / "prompts"
DEFAULT_CONFIG = ROOT / "judge.toml"

#: Where the submission queue and the spend ledger live: a checkout of the
#: private repository the droplet pushes to every six hours. The job never
#: touches the droplet itself and has no shell there.
DEFAULT_WORK = Path(os.environ.get("AGORUNITED_WORK", ROOT.parent / "agorunited-submissions"))


class Settings:
    def __init__(self, data: dict, work: Path, content: Path):
        self.data = data
        #: Private repository checkout: queue/, decisions/, state/.
        self.work = Path(work)
        #: Published content in this public repository: content/problems, content/approaches.
        self.content = Path(content)

    # ------------------------------------------------------------ sections

    def section(self, name: str) -> dict:
        return dict(self.data.get(name) or {})

    def spend(self) -> dict:
        return self.section("spend")

    def price(self, model: str) -> dict:
        prices = self.data.get("prices") or {}
        if model not in prices:
            raise KeyError(
                f"No price for the model “{model}” in judge.toml. Add one before running: "
                "the ceiling is only as true as the prices under it."
            )
        return prices[model]

    def cost(self, input_tokens: int, output_tokens: int, cached_tokens: int, model: str) -> float:
        """Dollars for one call. Cached input is billed at its own rate, so
        cached tokens are taken out of the plain input count first."""
        price = self.price(model)
        plain = max(input_tokens - cached_tokens, 0)
        return (
            plain * price["input"]
            + cached_tokens * price.get("cached_input", price["input"])
            + output_tokens * price["output"]
        ) / 1_000_000

    # ------------------------------------------------------------ paths

    @property
    def queue(self) -> Path:
        return self.work / "queue"

    @property
    def decisions(self) -> Path:
        return self.work / "decisions"

    @property
    def state(self) -> Path:
        return self.work / "state"

    def prompt(self, name: str) -> str:
        return (PROMPTS / f"{name}.txt").read_text(encoding="utf-8").strip()


def load(path=None, work=None, content=None, overrides=None) -> Settings:
    path = Path(path or os.environ.get("AGORUNITED_CONFIG") or DEFAULT_CONFIG)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for section, key, value in overrides or ():
        data.setdefault(section, {})[key] = value
    return Settings(data, work or DEFAULT_WORK, content or (ROOT / "content"))
