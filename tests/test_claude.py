"""The Claude provider against the real Anthropic SDK, with a mocked transport.

Deselected by default because importing the SDK alone can take several seconds
(notably on Windows). CI runs it; locally use:  pytest -m "claude_sdk or not claude_sdk"
"""

import json

import httpx2
import pytest

from groundlint.llm import LLMError
from groundlint.llm.anthropic_client import AnthropicProvider

pytestmark = pytest.mark.claude_sdk

SCHEMA = {"type": "object"}


def claude_stream(model: str, text: str, stop: str) -> httpx2.Response:
    usage = {"input_tokens": 1, "output_tokens": 1}
    message = {"id": "m", "type": "message", "role": "assistant", "model": model, "usage": usage}
    message |= {"content": [], "stop_reason": None, "stop_sequence": None}
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": usage,
        },
        {"type": "message_stop"},
    ]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)


def claude(handler, model: str = "claude-opus-5-6") -> AnthropicProvider:
    import anthropic

    client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicProvider(model, api_key="sk-ant-test", http_client=client)


def test_claude_request_uses_fallbacks_and_structured_output() -> None:
    requests = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append((request, json.loads(request.content)))
        return claude_stream("claude-opus-5-6", '{"ok": true}', "end_turn")

    provider = claude(handler)
    assert provider.complete_json("s", "u", SCHEMA) == '{"ok": true}'
    request, body = requests[0]
    assert request.url.path == "/v1/messages"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback" in request.headers["anthropic-beta"]
    assert body["output_config"]["format"]["schema"] == SCHEMA
    assert "temperature" not in body and "thinking" not in body


def test_claude_drops_effort_for_models_without_it() -> None:
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        if "effort" in bodies[-1].get("output_config", {}):
            error = {"type": "invalid_request_error", "message": "effort is not supported"}
            return httpx2.Response(400, json={"type": "error", "error": error})
        return claude_stream("claude-haiku-4-5", "{}", "end_turn")

    assert claude(handler, "claude-haiku-4-5").complete_json("s", "u", SCHEMA) == "{}"
    assert "fallbacks" not in bodies[-1] and "format" in bodies[-1]["output_config"]


def test_claude_refusal_and_bad_key() -> None:
    refusing = claude(lambda r: claude_stream("claude-opus-5-6", "", "refusal"))
    with pytest.raises(LLMError) as refused:
        refusing.complete_json("s", "u", SCHEMA)
    assert refused.value.refusal and not refused.value.fatal

    error = {"type": "error", "error": {"type": "authentication_error", "message": "no"}}
    with pytest.raises(LLMError) as denied:
        claude(lambda r: httpx2.Response(401, json=error)).complete_json("s", "u", SCHEMA)
    assert denied.value.fatal
