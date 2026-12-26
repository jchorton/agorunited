"""xAI (Grok), through its OpenAI-shaped chat completions endpoint.

xAI documents no per-key spending cap, so nothing here relies on the provider to
stop. The ceiling is the job's own, in judge/spend.py, and it is checked before
every call.
"""

from judge.providers import Adapter as Base, ProviderError, Reply, api_key, post_json


class Adapter(Base):
    name = "xai"

    def complete(self, instructions, data, max_output_tokens):
        settings = self.settings
        payload = {
            "model": settings["model"],
            "max_tokens": max_output_tokens,
            "temperature": settings.get("temperature", 0),
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": data},
            ],
        }
        answer = post_json(
            settings.get("endpoint", "https://api.x.ai/v1/chat/completions"),
            {"Authorization": f"Bearer {api_key(settings)}"},
            payload,
            settings.get("timeout_seconds", 180),
        )
        try:
            choice = answer["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError(f"Unexpected answer shape from xAI: {answer}") from error
        if choice.get("finish_reason") == "length":
            raise ProviderError(
                "The model ran out of output tokens before finishing its JSON. Raise "
                "max_output_tokens in judge.toml rather than accepting a truncated rating."
            )
        usage = answer.get("usage") or {}
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        return Reply(
            text=text,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            cached_input_tokens=int(cached or 0),
            model=str(answer.get("model") or settings["model"]),
        )
