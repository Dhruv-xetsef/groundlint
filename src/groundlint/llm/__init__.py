"""The provider registry, construction, and detection of local model servers."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx2

from .base import LLMError, Provider, Schema, is_local_url
from .ollama import OllamaProvider, pick_model
from .openai_compat import OpenAICompatProvider


@dataclass(frozen=True)
class ProviderSpec:
    label: str
    base_url: str
    default_model: str | None
    key_variables: tuple[str, ...] = ()
    needs_key: bool = False


PROVIDERS: dict[str, ProviderSpec] = {
    "ollama": ProviderSpec("Ollama (local, free)", "http://127.0.0.1:11434", None),
    "lmstudio": ProviderSpec("LM Studio (local, free)", "http://127.0.0.1:1234/v1", None),
    "vllm": ProviderSpec("vLLM (local)", "http://127.0.0.1:8000/v1", None),
    "openai": ProviderSpec(
        "OpenAI", "https://api.openai.com/v1", "gpt-6-luna", ("OPENAI_API_KEY",), True
    ),
    "anthropic": ProviderSpec(
        # Not needs_key: the SDK also accepts an `ant auth login` sign-in.
        "Anthropic (Claude)",
        "https://api.anthropic.com",
        "claude-opus-5-6",
        ("ANTHROPIC_API_KEY",),
    ),
    "gemini": ProviderSpec(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-3.8-flash",
        ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        True,
    ),
    "openrouter": ProviderSpec(
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        "openai/gpt-6-luna",
        ("OPENROUTER_API_KEY",),
        True,
    ),
    "custom": ProviderSpec("Another OpenAI-compatible URL", "", None),
}

SUGGESTED_OLLAMA_MODEL = "qwen3.5:4b"


def ollama_url(env: Mapping[str, str]) -> str:
    """Honour ``OLLAMA_HOST``, which may be ``host``, ``host:port`` or a URL."""
    host = env.get("OLLAMA_HOST", "").strip().rstrip("/")
    if not host:
        return PROVIDERS["ollama"].base_url
    if "://" not in host:
        host = "http://" + host
    host = host.replace("//0.0.0.0", "//127.0.0.1")
    return host if host.rsplit(":", 1)[-1].isdigit() else f"{host}:11434"


def create_provider(
    name: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: float | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> Provider:
    """Build the provider, choosing a model when a local server was given none."""
    spec = PROVIDERS[name]
    url = base_url or spec.base_url
    if not url:
        raise LLMError("the custom provider needs a base URL (--base-url)", fatal=True)
    timeout = timeout or (300.0 if is_local_url(url) else 120.0)
    model = model or spec.default_model

    if name == "anthropic":
        from .anthropic_client import AnthropicProvider

        custom_url = url if url != spec.base_url else None
        return AnthropicProvider(model or "", api_key, custom_url, timeout)
    if spec.needs_key and not api_key:
        raise LLMError(
            f"{spec.label} needs an API key: "
            f"set {spec.key_variables[0]} or run `groundlint config`",
            fatal=True,
        )
    if name == "ollama":
        ollama = OllamaProvider(model or "", url, timeout, transport)
        if not ollama.model:
            ollama.model = pick_model(ollama.installed_models()) or ""
        if not ollama.model:
            raise LLMError(
                f"Ollama has no chat model. Run: ollama pull {SUGGESTED_OLLAMA_MODEL}", fatal=True
            )
        return ollama
    provider = OpenAICompatProvider(name, model or "", url, api_key, timeout, transport)
    if not provider.model:
        provider.model = _first_chat_model(provider.list_models()) or ""
    if not provider.model:
        raise LLMError("no model found on the server; choose one with --model", fatal=True)
    return provider


def detect_local(
    env: Mapping[str, str], transport: httpx2.BaseTransport | None = None
) -> tuple[tuple[str, str, str] | None, str]:
    """Look for a running local server.

    Returns ``((provider, base_url, model) or None, hint)``. Cloud APIs are never
    picked automatically, even when a key is present.
    """
    candidates = [
        ("ollama", ollama_url(env)),
        ("lmstudio", PROVIDERS["lmstudio"].base_url),
        ("vllm", PROVIDERS["vllm"].base_url),
    ]

    # A listening local server accepts instantly; Windows takes seconds to refuse.
    quick = httpx2.Timeout(3.0, connect=0.4)

    def probe(candidate: tuple[str, str]) -> tuple[str | None, bool]:
        name, url = candidate
        try:
            if name == "ollama":
                ollama = OllamaProvider("", url, quick, transport)
                try:
                    return pick_model(ollama.installed_models()), True
                finally:
                    ollama.close()
            server = OpenAICompatProvider(name, "", url, timeout=quick, transport=transport)
            try:
                return _first_chat_model(server.list_models()), True
            finally:
                server.close()
        except Exception:  # whatever is on that port, it must not break the run
            return None, False

    with ThreadPoolExecutor(max_workers=len(candidates)) as pool:
        results = list(pool.map(probe, candidates))
    for (name, url), (model, _) in zip(candidates, results, strict=True):
        if model:
            return (name, url, model), ""
    if results[0][1]:
        return (
            None,
            f"Ollama is running but has no chat model: ollama pull {SUGGESTED_OLLAMA_MODEL}",
        )
    return None, "no local model server found (Ollama, LM Studio or vLLM)"


def _first_chat_model(models: list[str]) -> str | None:
    return next((m for m in models if "embed" not in m.lower()), None)


__all__ = [
    "PROVIDERS",
    "SUGGESTED_OLLAMA_MODEL",
    "LLMError",
    "Provider",
    "ProviderSpec",
    "Schema",
    "create_provider",
    "detect_local",
    "is_local_url",
    "ollama_url",
]
