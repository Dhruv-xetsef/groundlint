import json
import sys

import httpx2
import pytest

from groundlint.llm import LLMError, create_provider, detect_local, is_local_url, ollama_url
from groundlint.llm.ollama import pick_model

SCHEMA = {"type": "object"}


def server(handler) -> httpx2.MockTransport:
    return httpx2.MockTransport(handler)


def chat_reply(text: str) -> httpx2.Response:
    return httpx2.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_openai_compatible_drops_what_the_server_rejects() -> None:
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        bodies.append(body)
        assert request.headers["authorization"] == "Bearer sk-test"
        for field in ("response_format", "temperature"):
            if field in body:
                return httpx2.Response(400, json={"error": {"message": f"bad {field}"}})
        return chat_reply("{}")

    provider = create_provider(
        "openrouter", api_key="sk-test", transport=server(handler), timeout=5
    )
    assert provider.complete_json("s", "u", SCHEMA) == "{}"
    assert "response_format" not in bodies[-1] and "temperature" not in bodies[-1]
    assert bodies[0]["response_format"]["type"] == "json_schema"
    assert provider.model == "openai/gpt-6-luna" and not provider.local


@pytest.mark.parametrize(
    ("status", "fatal"), [(401, True), (404, True), (500, False), (429, False)]
)
def test_openai_compatible_errors(status: int, fatal: bool) -> None:
    handler = lambda r: httpx2.Response(status, headers={"retry-after": "0"})  # noqa: E731
    provider = create_provider("openai", api_key="k", transport=server(handler))
    with pytest.raises(LLMError) as caught:
        provider.complete_json("s", "u", SCHEMA)
    assert caught.value.fatal is fatal


def test_unreachable_server_is_fatal_with_a_hint() -> None:
    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    provider = create_provider("ollama", model="m", transport=server(down))
    with pytest.raises(LLMError, match="ollama serve") as caught:
        provider.complete_json("s", "u", SCHEMA)
    assert caught.value.fatal


def test_ollama_picks_a_model_and_retries_without_think() -> None:
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/tags":
            return httpx2.Response(200, json={"models": [{"name": "llama3.2:3b"}]})
        bodies.append(json.loads(request.content))
        if "think" in bodies[-1]:
            return httpx2.Response(400, json={"error": "model does not support thinking"})
        return httpx2.Response(200, json={"message": {"content": "{}"}})

    provider = create_provider("ollama", transport=server(handler))
    assert provider.model == "llama3.2:3b" and provider.local
    assert provider.complete_json("s", "u", SCHEMA) == "{}"
    assert bodies[-1]["format"] == SCHEMA and "think" not in bodies[-1]


def test_missing_ollama_model_says_how_to_get_it() -> None:
    provider = create_provider(
        "ollama", model="nope", transport=server(lambda r: httpx2.Response(404))
    )
    with pytest.raises(LLMError, match="ollama pull nope"):
        provider.complete_json("s", "u", SCHEMA)


def test_model_choice_skips_cloud_and_embedding_models() -> None:
    installed = [
        {"name": "nomic-embed-text:latest", "details": {"family": "nomic-bert"}},
        {"name": "gpt-oss:120b-cloud"},
        {"name": "mistral:7b", "details": {"parameter_size": "7.2B"}},
        {"name": "qwen3.5:27b", "details": {"parameter_size": "27B"}},
        {"name": "qwen3.5:4b", "details": {"parameter_size": "4.7B"}},
    ]
    assert pick_model(installed) == "qwen3.5:4b"
    assert pick_model(installed[:2]) is None


def test_detection_prefers_ollama_then_lm_studio() -> None:
    def lm_studio_only(request: httpx2.Request) -> httpx2.Response:
        if request.url.port == 1234:
            return httpx2.Response(200, json={"data": [{"id": "embed-x"}, {"id": "qwen"}]})
        raise httpx2.ConnectError("refused", request=request)

    found, _ = detect_local({}, server(lm_studio_only))
    assert found == ("lmstudio", "http://127.0.0.1:1234/v1", "qwen")

    def nothing(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404)

    found, hint = detect_local({}, server(nothing))
    assert found is None and "no local model server" in hint


def test_urls() -> None:
    assert ollama_url({"OLLAMA_HOST": "0.0.0.0"}) == "http://127.0.0.1:11434"
    assert ollama_url({"OLLAMA_HOST": "gpu-box:80"}) == "http://gpu-box:80"
    assert is_local_url("http://localhost:1234/v1") and is_local_url("http://192.168.1.4")
    assert not is_local_url("https://api.openai.com/v1")


def test_claude_without_the_extra_says_how_to_get_it(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)  # makes the import fail
    with pytest.raises(LLMError, match=r"groundlint\[claude\]") as caught:
        create_provider("anthropic", api_key="k")
    assert caught.value.fatal


def test_cloud_providers_need_a_key_but_local_ones_do_not() -> None:
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        create_provider("openai")
    with pytest.raises(LLMError, match="base URL"):
        create_provider("custom")
