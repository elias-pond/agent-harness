import json

import httpx
import pytest

from agent_harness.context import Message
from agent_harness.models import Generation, Model
from agent_harness.providers import ProviderClient, ProviderFailure, reset_seconds


@pytest.mark.parametrize(
    ("provider", "endpoint", "header", "response", "assert_payload"),
    [
        ("openai", "/v1/responses", "authorization",
         {"output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
          "status": "completed", "usage": {"input_tokens": 3, "output_tokens": 2}},
         lambda body: body["reasoning"]["effort"] == "high" and body["max_output_tokens"] == 128),
        ("anthropic", "/v1/messages", "x-api-key",
         {"content": [{"type": "thinking", "thinking": "private"}, {"type": "text", "text": "ok"}],
          "stop_reason": "end_turn", "usage": {"input_tokens": 1, "cache_read_input_tokens": 2, "output_tokens": 2}},
         lambda body: body["output_config"]["effort"] == "high" and body["max_tokens"] == 128),
        ("gemini", "/v1beta/models/model:generateContent", "x-goog-api-key",
         {"candidates": [{"content": {"parts": [{"text": "private", "thought": True}, {"text": "ok"}]}, "finishReason": "STOP"}],
          "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1, "thoughtsTokenCount": 1, "totalTokenCount": 5}},
         lambda body: body["generationConfig"] == {"maxOutputTokens": 128, "thinkingConfig": {"thinkingLevel": "HIGH"}}),
        ("openrouter", "/api/v1/chat/completions", "authorization",
         {"choices": [{"message": {"content": "ok", "reasoning": "private"}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost": 0.00002}},
         lambda body: body["provider"]["max_price"]["request"] == 0 and body["reasoning"]["exclude"]),
        ("ollama", "/api/chat", None,
         {"message": {"content": "ok", "thinking": "private"}, "done_reason": "stop",
          "prompt_eval_count": 3, "eval_count": 2},
         lambda body: body["think"] == "high" and body["options"] == {"num_predict": 128, "num_ctx": 1024}),
    ],
)
def test_provider_wire_contracts(provider, endpoint, header, response, assert_payload):
    def handle(request):
        if provider == "openai" and request.url.path == f"{endpoint}/input_tokens":
            body = json.loads(request.content)
            assert body["reasoning"]["effort"] == "high" and "max_output_tokens" not in body
            return httpx.Response(200, json={"input_tokens": 3})
        assert request.url.path == endpoint
        if header:
            assert request.headers[header].endswith("test-key")
        else:
            assert "authorization" not in request.headers
        assert assert_payload(json.loads(request.content))
        return httpx.Response(200, json=response)

    options = {f"{provider.upper()}_API_KEY": "test-key"}
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        model = Model(provider=provider, model="model", input_bound=1024, thinking="levels",
                      efforts=("low", "medium", "high"), input_price=2, output_price=5)
        request = Generation(messages=[Message(role="user", content="hello")], thinking="xhigh")
        result, _ = ProviderClient(client, options).generate(model, request, 128, 0)
    assert result.text == "ok"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (3, 2)
    assert result.usage.cost_usd_micros == {"ollama": 0, "openrouter": 20}.get(provider, 16)


def test_chatgpt_stream_uses_public_responses_contract():
    def handle(request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["authorization"] == "Bearer oauth-token"
        body = json.loads(request.content)
        assert body["stream"] and body["store"] is False and "max_output_tokens" not in body
        event = {"type": "response.completed", "response": {"status": "completed",
                 "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                 "usage": {"input_tokens": 3, "output_tokens": 2}}}
        return httpx.Response(200, text=f"event: response.completed\ndata: {json.dumps(event)}\n\n")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        model = Model(provider="chatgpt", model="model", input_bound=1024)
        request = Generation(messages=[Message(role="user", content="hello")])
        result, _ = ProviderClient(client, {}).generate(model, request, 128, 0, "oauth-token")
    assert result.text == "ok" and result.usage.cost_usd_micros is None


def test_midstream_chatgpt_quota_pauses_with_retry_after():
    body = 'data: {"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}\n\n'
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"retry-after": "17"}, text=body),
    )) as client:
        model = Model(provider="chatgpt", model="model", input_bound=1024)
        request = Generation(messages=[Message(role="user", content="hello")])
        with pytest.raises(ProviderFailure) as error:
            ProviderClient(client, {}).generate(model, request, 128, 0, "oauth-token")
    assert error.value.reason == "provider_quota" and error.value.retryable and error.value.retry_after == 17
    assert reset_seconds("1m2s250ms", 0) == 63
    assert reset_seconds("Thu, 01 Jan 1970 00:00:12 GMT", 0) == 12


def test_openai_input_bound_prevents_generation():
    def handle(request):
        assert request.url.path == "/v1/responses/input_tokens"
        return httpx.Response(200, json={"input_tokens": 51})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        model = Model(provider="openai", model="model", input_bound=50)
        request = Generation(messages=[Message(role="user", content="hello")])
        with pytest.raises(ProviderFailure, match="input_exceeds_bound"):
            ProviderClient(client, {"OPENAI_API_KEY": "test-key"}).generate(model, request, 128, 0)
