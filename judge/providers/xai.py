"""xAI (Grok).

What xAI's documentation says, read 2026-12-27, and why this adapter looks the
way it does:

- The API lives at ``https://api.grok.com/v1``. The old ``api.x.ai`` host
  answers 404 on every path, which is what the owner's first real run hit: the
  key was never the problem. The address is in judge.toml, not here, so the
  next move does not need a code change.
- The Responses API is current and Chat Completions is marked deprecated, a
  "legacy endpoint, limited updates" that "delivers strictly worse
  performance". This adapter speaks Responses by default and keeps Chat
  Completions behind ``api = "chat"`` in case the newer one disagrees with us.
- grok-4.7 is a reasoning model: it thinks before it answers. xAI advises
  streaming and a client timeout of at least 900 seconds. Reasoning effort is
  set explicitly, from configuration, so a change in the model's own default
  cannot quietly change what a rating means.
- Every answer carries ``usage.cost_in_usd_ticks``, the exact charge for that
  request, at 10^10 ticks to the dollar. That is better than any arithmetic of
  ours, so it is passed to the ledger and used in place of the price table.

xAI documents no per-key spending cap, so nothing here relies on the provider
to stop. The ceiling is the job's own, in judge/spend.py.
"""

from judge.providers import (
    Adapter as Base, ProviderError, Reply, api_key, post_json, post_stream,
)

BASE_URL = "https://api.grok.com/v1"
TICKS_TO_USD = 10_000_000_000


class Adapter(Base):
    name = "xai"

    # ------------------------------------------------------------ requests

    def complete(self, instructions, data, max_output_tokens):
        settings = self.settings
        chat = settings.get("api", "responses") == "chat"
        base = settings.get("base_url", BASE_URL).rstrip("/")
        messages = [
            {"role": "system", "content": instructions},
            {"role": "user", "content": data},
        ]
        if chat:
            url = f"{base}/chat/completions"
            payload = {
                "model": settings["model"],
                "max_tokens": max_output_tokens,
                "temperature": settings.get("temperature", 0),
                "messages": messages,
            }
            if settings.get("reasoning_effort"):
                payload["reasoning_effort"] = settings["reasoning_effort"]
        else:
            url = f"{base}/responses"
            payload = {
                "model": settings["model"],
                # Caps the answer only: xAI documents that reasoning tokens do
                # not count against it. They are still billed as output.
                "max_output_tokens": max_output_tokens,
                "temperature": settings.get("temperature", 0),
                "input": messages,
                # Nothing is kept on xAI's side: a submission is not ours to
                # leave lying about, and no call of ours continues another.
                "store": False,
            }
            if settings.get("reasoning_effort"):
                payload["reasoning"] = {"effort": settings["reasoning_effort"]}
        headers = {"Authorization": f"Bearer {api_key(settings)}"}
        timeout = settings.get("timeout_seconds", 900)
        if settings.get("stream", True):
            return self._streamed(url, headers, payload, timeout, chat)
        answer = post_json(url, headers, payload, timeout)
        return self._chat_reply(answer) if chat else self._responses_reply(answer)

    # ------------------------------------------------------------ streaming

    def _streamed(self, url, headers, payload, timeout, chat):
        """Both shapes stream. Chat Completions sends deltas and ends with
        [DONE]; the Responses API sends events and ends with one that carries
        the whole response, which is the easier of the two to be sure about."""
        pieces, usage, model, finish, whole = [], {}, None, None, None
        for frame in post_stream(url, headers, payload, timeout):
            if not chat:
                if frame.get("type") == "response.completed" and frame.get("response"):
                    whole = frame["response"]
                elif frame.get("type") == "response.failed":
                    raise ProviderError(f"xAI reported the response failed: {frame}")
                continue
            if frame.get("usage"):
                usage = frame["usage"]
            model = frame.get("model") or model
            for choice in frame.get("choices") or ():
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    pieces.append(piece)
                finish = choice.get("finish_reason") or finish
        if not chat:
            if whole is None:
                raise ProviderError(
                    "The stream ended without a completed response. Nothing was rated."
                )
            return self._responses_reply(whole)
        if not pieces:
            raise ProviderError(
                "xAI streamed no answer at all. Nothing was rated. If this repeats, run "
                "“python3 -m judge check”."
            )
        self._check_finish(finish)
        return self._chat_reply({"choices": [{"message": {"content": "".join(pieces)},
                                             "finish_reason": finish}],
                                 "usage": usage, "model": model})

    # ------------------------------------------------------------ shaping

    def _check_finish(self, reason):
        if reason in ("length", "max_output_tokens", "incomplete"):
            raise ProviderError(
                "The model ran out of answer tokens before finishing its JSON. Raise "
                "max_output_tokens in judge.toml rather than accepting a truncated rating."
            )

    def _chat_reply(self, answer):
        try:
            choice = answer["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError(f"Unexpected answer shape from xAI: {answer}") from error
        self._check_finish(choice.get("finish_reason"))
        return self._reply(text, answer.get("usage") or {}, answer.get("model"))

    def _responses_reply(self, answer):
        if answer.get("status") == "incomplete":
            self._check_finish((answer.get("incomplete_details") or {}).get("reason")
                               or "incomplete")
        pieces = []
        for item in answer.get("output") or ():
            if item.get("type") != "message":
                continue          # reasoning items are not the answer
            for block in item.get("content") or ():
                if block.get("type") == "output_text" and block.get("text"):
                    pieces.append(block["text"])
        if not pieces:
            raise ProviderError(f"xAI returned no answer text: {str(answer)[:400]}")
        return self._reply("".join(pieces), answer.get("usage") or {}, answer.get("model"))

    def _reply(self, text, usage, model):
        """Output tokens include the model's thinking, which is billed as
        output. Where the two are reported apart, they are added, so the ledger
        counts what is actually charged."""
        details = usage.get("output_tokens_details") or usage.get("completion_tokens_details") or {}
        output = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
        reasoning = int(details.get("reasoning_tokens", 0) or 0)
        if reasoning > output:
            output += reasoning
        cached_details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
        cached = usage.get("cached_tokens", cached_details.get("cached_tokens", 0))
        ticks = usage.get("cost_in_usd_ticks")
        return Reply(
            text=text,
            input_tokens=int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0),
            output_tokens=output,
            cached_input_tokens=int(cached or 0),
            model=str(model or self.settings["model"]),
            billed_usd=(int(ticks) / TICKS_TO_USD) if ticks else None,
        )
