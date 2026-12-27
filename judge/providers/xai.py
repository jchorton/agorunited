"""xAI (Grok), through its OpenAI-shaped chat completions endpoint.

Two things about this provider shape the adapter, both from xAI's own
documentation (read 2026-12-27):

- grok-4.7 is a reasoning model. It can think for minutes before it says
  anything, and xAI's advice is to stream and to set a client timeout of at
  least 900 seconds, 1800 for long runs. A 180-second timeout, which is what
  this adapter started with, times out on a perfectly healthy call.
- Reasoning effort is set per request and grok-4.7 defaults to "high". It is
  set explicitly here, from configuration, so that a change of model default
  cannot quietly change what a rating means.

xAI documents no per-key spending cap, so nothing here relies on the provider
to stop. The ceiling is the job's own, in judge/spend.py, and it is checked
before every call.
"""

from judge.providers import (
    Adapter as Base, ProviderError, Reply, api_key, post_json, post_stream,
)

ENDPOINT = "https://api.x.ai/v1/chat/completions"


class Adapter(Base):
    name = "xai"

    def complete(self, instructions, data, max_output_tokens):
        settings = self.settings
        payload = {
            "model": settings["model"],
            # Caps the answer only: xAI documents that reasoning tokens do not
            # count against it. They are still billed as output.
            "max_tokens": max_output_tokens,
            "temperature": settings.get("temperature", 0),
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": data},
            ],
        }
        if settings.get("reasoning_effort"):
            payload["reasoning_effort"] = settings["reasoning_effort"]
        url = settings.get("endpoint", ENDPOINT)
        timeout = settings.get("timeout_seconds", 900)
        headers = {"Authorization": f"Bearer {api_key(settings)}"}
        if settings.get("stream", True):
            return self._streamed(url, headers, payload, timeout)
        return self._whole(url, headers, payload, timeout)

    # ------------------------------------------------------------ reading

    def _whole(self, url, headers, payload, timeout):
        answer = post_json(url, headers, payload, timeout)
        try:
            choice = answer["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError(f"Unexpected answer shape from xAI: {answer}") from error
        self._check_finish(choice.get("finish_reason"))
        return self._reply(text, answer.get("usage") or {}, answer.get("model"))

    def _streamed(self, url, headers, payload, timeout):
        pieces, usage, model, finish = [], {}, None, None
        for frame in post_stream(url, headers, payload, timeout):
            if frame.get("usage"):
                usage = frame["usage"]
            model = frame.get("model") or model
            for choice in frame.get("choices") or ():
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    pieces.append(piece)
                finish = choice.get("finish_reason") or finish
        if not pieces:
            raise ProviderError(
                "xAI streamed no answer at all. Nothing was rated. If this repeats, check the "
                "key and the model name in judge.toml."
            )
        self._check_finish(finish)
        return self._reply("".join(pieces), usage, model)

    # ------------------------------------------------------------ shaping

    def _check_finish(self, reason):
        if reason == "length":
            raise ProviderError(
                "The model ran out of answer tokens before finishing its JSON. Raise "
                "max_output_tokens in judge.toml rather than accepting a truncated rating."
            )

    def _reply(self, text, usage, model):
        """Output tokens include the model's reasoning, which is billed as
        output. Where xAI reports the two separately, they are added, so the
        ledger counts what is actually charged."""
        details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        output = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
        reasoning = int(details.get("reasoning_tokens", 0) or 0)
        if reasoning and reasoning > output:
            # Some shapes report the visible answer and the reasoning apart.
            output += reasoning
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        return Reply(
            text=text,
            input_tokens=int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0),
            output_tokens=output,
            cached_input_tokens=int(cached or 0),
            model=str(model or self.settings["model"]),
        )
