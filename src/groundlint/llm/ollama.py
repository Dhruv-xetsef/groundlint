"""Ollama's native API, which supports JSON-schema constrained output."""

from __future__ import annotations

from typing import Any

import httpx2

from .base import LLMError, Provider, Schema, error_message, make_client, send

# Families known to follow instructions well, best first. Used when no model is set.
_PREFERRED = (
    "qwen3.5",
    "qwen3",
    "gemma4",
    "llama3.2",
    "llama3.1",
    "qwen2.5",
    "gemma3",
    "mistral",
    "phi4",
    "gpt-oss",
)
_IDEAL_BILLIONS = 6.0  # big enough to judge well, small enough for a laptop


class OllamaProvider(Provider):
    def __init__(
        self,
        model: str,
        base_url: str,
        timeout: float | httpx2.Timeout = 300.0,
        transport: httpx2.BaseTransport | None = None,
    ):
        super().__init__("ollama", model, base_url)
        self._client = make_client(self.base_url, timeout, transport=transport)
        self._disable_thinking = True  # thinking models are slow and judge no better here

    def complete_json(self, system: str, user: str, schema: Schema) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": schema,
            "options": {"temperature": 0, "num_ctx": 8192},
        }
        if self._disable_thinking:
            body["think"] = False
        response = self._send("POST", "api/chat", body)
        if response.status_code == 400 and "think" in error_message(response).lower():
            self._disable_thinking = False
            body.pop("think", None)
            response = self._send("POST", "api/chat", body)
        if response.status_code == 404:
            raise LLMError(
                f"model '{self.model}' is not installed. Run: ollama pull {self.model}", fatal=True
            )
        if response.status_code >= 400:
            raise LLMError(f"Ollama error: {error_message(response)}")
        try:
            return str(response.json()["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError("Ollama returned an unexpected response") from exc

    def list_models(self) -> list[str]:
        return [model["name"] for model in self.installed_models()]

    def installed_models(self) -> list[dict[str, Any]]:
        response = self._send("GET", "api/tags")
        if response.status_code >= 400:
            raise LLMError(f"Ollama error: {error_message(response)}")
        try:
            return [m for m in response.json()["models"] if isinstance(m.get("name"), str)]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LLMError(f"{self.base_url} does not look like an Ollama server") from exc

    def close(self) -> None:
        self._client.close()

    def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx2.Response:
        server = f"Ollama at {self.base_url} (is `ollama serve` running?)"
        return send(self._client, method, path, body=body, server=server)


def pick_model(installed: list[dict[str, Any]]) -> str | None:
    """Choose a local chat model: never an embedding model or a cloud-hosted one."""

    def usable(model: dict[str, Any]) -> bool:
        name = model["name"].lower()
        family = str((model.get("details") or {}).get("family", "")).lower()
        remote = name.endswith(("-cloud", ":cloud")) or bool(model.get("remote_host"))
        return not (remote or "embed" in name or family.endswith("bert"))

    def billions(model: dict[str, Any]) -> float:
        size = str((model.get("details") or {}).get("parameter_size", "")).upper()
        try:
            return float(size.rstrip("BM")) / (1000 if size.endswith("M") else 1)
        except ValueError:
            return 0.0

    def rank(model: dict[str, Any]) -> tuple[int, float]:
        family = model["name"].split("/")[-1].split(":")[0].lower()
        preference = next(
            (i for i, name in enumerate(_PREFERRED) if family.startswith(name)), len(_PREFERRED)
        )
        return preference, abs(billions(model) - _IDEAL_BILLIONS)

    candidates = sorted(filter(usable, installed), key=rank)
    return candidates[0]["name"] if candidates else None
