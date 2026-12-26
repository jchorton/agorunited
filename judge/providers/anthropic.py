"""Anthropic (Claude). Written so that the second opinion, or a change of
provider, is a configuration change and not a code change. Untested against the
live API; the shape follows the documented messages endpoint."""

from judge.providers import Adapter as Base, ProviderError, Reply, api_key, post_json


class Adapter(Base):
    name = "anthropic"

    def complete(self, instructions, data, max_output_tokens):
        settings = self.settings
        payload = {
            "model": settings["model"],
            "max_tokens": max_output_tokens,
            "temperature": settings.get("temperature", 0),
            "system": instructions,
            "messages": [{"role": "user", "content": data}],
        }
        answer = post_json(
            settings.get("endpoint", "https://api.anthropic.com/v1/messages"),
            {
                "x-api-key": api_key(settings),
                "anthropic-version": settings.get("api_version", "2023-06-01"),
            },
            payload,
            settings.get("timeout_seconds", 180),
        )
        try:
            text = "".join(
                block.get("text", "")
                for block in answer["content"]
                if block.get("type") == "text"
            )
        except (KeyError, TypeError) as error:
            raise ProviderError(f"Unexpected answer shape from Anthropic: {answer}") from error
        if answer.get("stop_reason") == "max_tokens":
            raise ProviderError(
                "The model ran out of output tokens before finishing its JSON. Raise "
                "max_output_tokens in judge.toml rather than accepting a truncated rating."
            )
        usage = answer.get("usage") or {}
        return Reply(
            text=text,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cached_input_tokens=int(usage.get("cache_read_input_tokens", 0) or 0),
            model=str(answer.get("model") or settings["model"]),
        )
