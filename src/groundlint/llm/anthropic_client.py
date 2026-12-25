"""Claude, through the official Anthropic SDK.

The SDK is the optional ``claude`` extra and is imported only when Claude is selected.
"""

from __future__ import annotations

from typing import Any

from .base import LLMError, Provider, Schema

DEFAULT_URL = "https://api.anthropic.com"
_NO_CREDENTIALS = "no Anthropic credentials: run `ant auth login` or set ANTHROPIC_API_KEY"
NOT_INSTALLED = (
    'Claude support is not installed. Run `uvx "groundlint[claude]" ...` '
    'or `pip install "groundlint[claude]"`'
)

# Models that accept server-side refusal fallbacks.
_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-mythos-5-2",
        "claude-fable-5-1",
        "claude-mythos-5-1",
        "claude-fable-5",
        "claude-opus-5-6",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-6",
        "claude-sonnet-5-5",
    }
)
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(Provider):
    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 120.0,
        http_client: Any = None,
    ):
        try:
            import anthropic  # deferred: keeps start-up fast for everyone else
        except ImportError as exc:
            raise LLMError(NOT_INSTALLED, fatal=True) from exc

        options: dict[str, Any] = {"timeout": timeout}
        if api_key:
            options["api_key"] = api_key
        if base_url:
            options["base_url"] = base_url
        if http_client is not None:
            options["http_client"] = http_client
        try:
            self._client = anthropic.Anthropic(**options)
        except Exception as exc:  # e.g. a broken credentials profile
            raise LLMError(f"could not set up the Anthropic client: {exc}", fatal=True) from exc
        super().__init__("anthropic", model, str(self._client.base_url))
        self._effort = True
        self._format = True

    def complete_json(self, system: str, user: str, schema: Schema) -> str:
        message = self._request(system, user, schema)
        if message.stop_reason == "schema_enforcement_failed":
            message = self._request(system, user, schema)  # resending can succeed
            if message.stop_reason == "schema_enforcement_failed":
                raise LLMError("the model could not produce a valid verdict")
        if message.stop_reason == "refusal":
            raise LLMError("the model declined to judge this claim", refusal=True)
        if message.stop_reason == "max_tokens":
            raise LLMError("the reply was cut off before it was complete")
        texts = [block.text for block in message.content if block.type == "text" and block.text]
        if not texts:
            raise LLMError("the model returned an empty reply")
        return str(texts[-1])

    def list_models(self) -> list[str]:
        return [model.id for model in self._call(lambda: list(self._client.models.list()))]

    def close(self) -> None:
        self._client.close()

    def _request(self, system: str, user: str, schema: Schema) -> Any:
        import anthropic

        while True:
            params: dict[str, Any] = {
                "model": self.model,
                "max_tokens": 16000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
            output: dict[str, Any] = {}
            if self._effort:
                output["effort"] = "medium"
            if self._format:
                output["format"] = {"type": "json_schema", "schema": schema}
            if output:
                params["output_config"] = output
            try:
                return self._call(lambda params=params: self._stream(params))
            except LLMError as exc:
                cause = exc.__cause__
                if not isinstance(cause, anthropic.BadRequestError):
                    raise
                # Older models reject newer parameters: drop the one named and retry.
                text = str(cause).lower()
                if self._effort and "effort" in text:
                    self._effort = False
                elif self._format and ("format" in text or "output_config" in text):
                    self._format = False
                else:
                    raise

    def _stream(self, params: dict[str, Any]) -> Any:
        if self.model in _FALLBACK_MODELS:
            manager: Any = self._client.beta.messages.stream(
                betas=[_FALLBACK_BETA], fallbacks="default", **params
            )
        else:
            manager = self._client.messages.stream(**params)
        with manager as stream:
            return stream.get_final_message()

    def _call(self, request: Any) -> Any:
        """Run one SDK call, translating its errors into messages for the user."""
        import anthropic

        try:
            return request()
        except anthropic.AuthenticationError as exc:
            raise LLMError("Anthropic rejected the credentials", fatal=True) from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError(f"Anthropic denied access: {exc.message}", fatal=True) from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(f"model '{self.model}' was not found", fatal=True) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Anthropic rate limit reached") from exc
        except anthropic.BadRequestError as exc:
            fatal = "credit balance" in str(exc).lower()
            raise LLMError(f"Anthropic rejected the request: {exc.message}", fatal=fatal) from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"cannot reach Anthropic at {self.base_url}") from exc
        except anthropic.AnthropicError as exc:
            raise LLMError(f"Anthropic request failed: {exc}") from exc
        except TypeError as exc:
            if "authentication" in str(exc).lower():
                raise LLMError(_NO_CREDENTIALS, fatal=True) from exc
            raise
