"""The one seam between the judging logic and whichever company's model runs it.

Everything above this package — screening, uniqueness, rating, the spend ledger
— knows only `Reply` and `Adapter.complete`. Changing provider is a line in
judge.toml and an API key in the environment. No judging logic is touched, and
the judge's instructions are not in this package either: they are plain text
files in judge/prompts/, so a provider change cannot quietly change what a
rating means.

To add a provider, write a module here with a class whose name is `Adapter`,
taking a settings dict and exposing `complete`, and name the module in
judge.toml. Nothing else registers it.
"""

import importlib
import json
import os
import urllib.error
import urllib.request
from typing import NamedTuple


class Reply(NamedTuple):
    """One answer from a model.

    Token counts come from the provider where it reports them, because the
    spend ledger must not guess what it can read. `billed_usd` is the exact
    charge where the provider states it — xAI returns one per request — and the
    ledger prefers it to its own arithmetic over the price table.
    """

    text: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    model: str
    billed_usd: float = None


class ProviderError(RuntimeError):
    """The model could not be reached, or answered with something unusable."""


class Adapter:
    """What every provider module must offer.

    complete() is given the instructions and the data separately and must keep
    them separate in whatever shape its API wants: the instructions go wherever
    that provider puts a system prompt, and the submitted text goes in a user
    turn. No provider is allowed to concatenate them, because the whole defence
    against a submission talking to the judge rests on the two staying apart.
    """

    #: Name used in judge.toml and written into every ledger line.
    name = ""

    def __init__(self, settings: dict):
        self.settings = settings

    def complete(self, instructions: str, data: str, max_output_tokens: int) -> Reply:
        raise NotImplementedError


def load(settings: dict) -> Adapter:
    """Return the adapter named by settings["provider"]."""
    name = settings.get("provider", "")
    if not name.isidentifier():
        raise ProviderError(f"{name!r} is not a provider module name.")
    try:
        module = importlib.import_module(f"judge.providers.{name}")
    except ModuleNotFoundError as error:
        raise ProviderError(
            f"No provider module judge/providers/{name}.py. Write one, or correct "
            "“provider” in judge.toml."
        ) from error
    return module.Adapter(settings)


def api_key(settings: dict) -> str:
    """Keys are read from the environment and never from a file in the
    repository, which is public. The variable's name is configurable so that two
    providers can be configured side by side."""
    variable = settings.get("key_variable", "")
    key = os.environ.get(variable, "").strip()
    if not key:
        raise ProviderError(
            f"The environment variable {variable or '(unset in judge.toml)'} is empty. "
            "The job needs the model API key there. Never put it in a file in this "
            "repository."
        )
    return key


def post_json(url: str, headers: dict, payload: dict, timeout: int) -> dict:
    """One HTTP POST of JSON, with the provider's errors turned into ours.

    No redirects are followed to another host and no cookies are kept, so a
    provider outage cannot send the submission anywhere else.
    """
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    for field, value in {"Content-Type": "application/json", **headers}.items():
        request.add_header(field, value)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler)
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:500]
        raise ProviderError(f"{url} answered {error.code}: {detail}") from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ProviderError(f"{url} could not be reached or read: {error}") from error


def post_stream(url: str, headers: dict, payload: dict, timeout: int):
    """POST and read a server-sent event stream, yielding each parsed frame.

    A reasoning model can think for minutes before it says anything, and a
    request that sends nothing back is indistinguishable from a dead one: that
    is what timed out on the owner's first real run. Streaming keeps bytes
    moving, so the timeout measures a stalled connection rather than a model
    taking its time.
    """
    body = json.dumps({**payload, "stream": True}).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    for field, value in {"Content-Type": "application/json", "Accept": "text/event-stream",
                         **headers}.items():
        request.add_header(field, value)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler)
    try:
        with opener.open(request, timeout=timeout) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    yield json.loads(data)
                except json.JSONDecodeError as error:
                    raise ProviderError(f"{url} sent a frame that is not JSON: {error}") from error
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:500]
        raise ProviderError(f"{url} answered {error.code}: {detail}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise ProviderError(f"{url} could not be reached or read: {error}") from error
