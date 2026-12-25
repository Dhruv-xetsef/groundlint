"""The OpenAI chat-completions protocol.

Covers OpenAI, OpenRouter, Gemini's compatibility endpoint, LM Studio, vLLM and any
other server that speaks it. Servers differ in which parameters they accept, so a
rejected request is retried without the parameter that was refused.
"""

from __future__ import annotations

from typing import Any

import httpx2

from .base import LLMError, Provider, Schema, error_message, make_client, send

_FORMATS = ("json_schema", "json_object", "none")


class OpenAICompatProvider(Provider):
    def __init__(
        self,
        name: str,
        model: str,
        base_url: str,
        api_key: str | None = None,
        timeout: float | httpx2.Timeout = 120.0,
        transport: httpx2.BaseTransport | None = None,
    ):
        super().__init__(name, model, base_url)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
        self._client = make_client(self.base_url, timeout, headers, transport)
        self._format = 0
        self._token_field: str | None = (
            "max_completion_tokens" if name == "openai" else "max_tokens"
        )
        self._temperature = True

    def complete_json(self, system: str, user: str, schema: Schema) -> str:
        for _ in range(6):  # each pass may drop or change one unsupported parameter
            response = self._send("POST", "chat/completions", self._body(system, user, schema))
            if response.status_code != 400 or not self._adapt(error_message(response).lower()):
                break
        self._raise_for_status(response)
        try:
            choice = response.json()["choices"][0]
            message = choice["message"]
            content = message.get("content")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"{self.name} returned an unexpected response") from exc
        if content:
            return str(content)
        if message.get("refusal"):
            raise LLMError("the model declined to judge this claim", refusal=True)
        if choice.get("finish_reason") == "length":
            raise LLMError("the reply was cut off before it was complete")
        raise LLMError("the model returned an empty reply")

    def list_models(self) -> list[str]:
        response = self._send("GET", "models")
        self._raise_for_status(response)
        try:
            ids = [str(model["id"]) for model in response.json()["data"]]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"{self.base_url} did not return a model list") from exc
        return [model.removeprefix("models/") for model in ids]

    def close(self) -> None:
        self._client.close()

    def _body(self, system: str, user: str, schema: Schema) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self._temperature:
            body["temperature"] = 0
        if self._token_field:
            # Reasoning models spend part of this budget before they answer.
            body[self._token_field] = 4096 if self.local else 16000
        if _FORMATS[self._format] == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "groundlint", "strict": True, "schema": schema},
            }
        elif _FORMATS[self._format] == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body

    def _adapt(self, message: str) -> bool:
        """Change the request after a 400. Returns False when nothing is left to try."""
        has_format = _FORMATS[self._format] != "none"
        if has_format and any(w in message for w in ("response_format", "json_schema", "schema")):
            self._format += 1
        elif self._temperature and "temperature" in message:
            self._temperature = False
        elif self._token_field and any(w in message for w in ("max_tokens", "max_completion")):
            other = "max_tokens" if self._token_field == "max_completion_tokens" else None
            self._token_field = other
        elif self._token_field and "context" in message:
            self._token_field = None
        elif has_format:
            self._format += 1
        else:
            return False
        return True

    def _raise_for_status(self, response: httpx2.Response) -> None:
        code = response.status_code
        if code < 400:
            return
        detail = error_message(response)
        if code in (401, 403):
            raise LLMError(f"{self.name} rejected the API key: {detail}", fatal=True)
        if code == 402:
            raise LLMError(f"{self.name} reports no remaining credit: {detail}", fatal=True)
        if code == 404:
            raise LLMError(f"model '{self.model}' or endpoint not found: {detail}", fatal=True)
        if code == 429:
            raise LLMError(f"{self.name} rate limit or quota reached: {detail}")
        raise LLMError(f"{self.name} error {code}: {detail}")

    def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx2.Response:
        return send(self._client, method, path, body=body, server=self.base_url)
