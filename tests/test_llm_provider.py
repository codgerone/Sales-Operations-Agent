"""OpenRouter 适配器：发出的请求、失败的识别、统一的结果。用模拟的传输层，不联网。"""

import json
from decimal import Decimal

import httpx2
import pytest
from llm_fakes import completion
from pydantic import SecretStr

from sales_ops.llm.errors import LABELS, ErrorKind, LLMError, Outcome
from sales_ops.llm.provider import LLMRequest, OpenRouterProvider

KEY = "sk-or-secret-key"
SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}
REQUEST = LLMRequest(
    model="test/model",
    messages=({"role": "system", "content": "s"}, {"role": "user", "content": "u"}),
    schema_name="Notice",
    schema=SCHEMA,
    reasoning_effort="low",
    max_tokens=4000,
)


def _provider(respond) -> OpenRouterProvider:
    client = httpx2.Client(transport=httpx2.MockTransport(respond))
    return OpenRouterProvider(SecretStr(KEY), "deny", http_client=client)


def _send(status: int = 200, **response):
    provider = _provider(lambda request: httpx2.Response(status, **response))
    return provider.send(provider.payload(REQUEST))


def test_request_as_sent():
    seen = []

    def respond(request):
        seen.append(request)
        return httpx2.Response(200, json=completion({"a": 1}))

    provider = _provider(respond)
    payload = provider.payload(REQUEST)
    provider.send(payload)
    (request,) = seen
    assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == payload  # 记录的请求就是发出的请求
    assert KEY not in json.dumps(payload)
    assert payload["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert payload["response_format"]["json_schema"] == {
        "name": "Notice",
        "strict": True,
        "schema": SCHEMA,
    }
    assert "temperature" not in payload


def test_reply_is_normalized():
    response = completion({"a": 1}, cost=0.00001234)
    reply = _send(json=response)
    assert reply.error is None
    assert reply.content == '{"a": 1}'
    assert reply.response == response
    assert (reply.served_model, reply.served_by) == ("test/model-0101", "TestHost")
    assert (reply.input_tokens, reply.cached_input_tokens) == (100, 10)
    assert (reply.output_tokens, reply.reasoning_tokens) == (40, 25)
    assert reply.cost_usd == Decimal("0.00001234")


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "invalid_request"),
        (401, "auth_failed"),
        (402, "insufficient_credit"),
        (403, "forbidden"),
        (404, "invalid_request"),
        (408, "timeout"),
        (422, "invalid_request"),
        (429, "rate_limited"),
        (500, "provider_error"),
        (503, "provider_error"),
    ],
)
def test_http_errors_are_told_apart_and_not_retried(status, kind):
    sent = []

    def respond(request):
        sent.append(request)
        body = {"error": {"code": status, "message": "说明", "metadata": {"raw": "细节"}}}
        return httpx2.Response(status, json=body)

    provider = _provider(respond)
    reply = provider.send(provider.payload(REQUEST))
    assert reply.error == kind
    assert reply.error_detail == f"HTTP {status}：说明；细节"
    assert reply.response["error"]["code"] == status
    assert len(sent) == 1


def test_error_page_that_is_not_json():
    reply = _send(502, text="<html>Bad Gateway</html>")
    assert (reply.error, reply.response) == ("provider_error", None)


@pytest.mark.parametrize("exc", [httpx2.ReadTimeout("t"), httpx2.ConnectError("c")])
def test_timeout_and_connection_failure(exc):
    def respond(request):
        raise exc

    provider = _provider(respond)
    reply = provider.send(provider.payload(REQUEST))
    assert (reply.error, reply.response) == ("timeout", None)
    assert reply.error_detail


def _refusal() -> dict:
    response = completion(None)
    response["choices"][0]["message"]["refusal"] = "不能回答"
    return response


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        ({"error": {"code": 502, "message": "上游断开"}}, "provider_error"),
        ({"choices": [{"error": {"message": "上游断开"}}]}, "provider_error"),
        ({"choices": []}, "provider_error"),
        (completion("", finish_reason="error"), "provider_error"),
        (completion('{"a": 1', finish_reason="length"), "truncated"),
        (completion(None, finish_reason="content_filter"), "refused"),
        (_refusal(), "refused"),
        (completion(None), "empty_output"),
        (completion(" \n"), "empty_output"),
    ],
)
def test_200_is_not_always_success(response, kind):
    reply = _send(json=response)
    assert reply.error == kind
    assert reply.error_detail
    assert reply.content is None
    assert reply.response == response


def test_truncated_reply_keeps_its_cost():
    assert _send(json=completion("{", finish_reason="length", cost=0.5)).cost_usd == Decimal("0.5")


def test_200_that_is_not_json():
    assert _send(text="ok").error == "provider_error"


def test_key_is_never_exposed():
    """服务方的报错回显了密钥：结果与记录中都没有。"""
    reply = _send(401, json={"error": {"message": f"bad key {KEY}", "echo": [KEY]}})
    assert reply.error == "auth_failed"
    assert KEY not in repr(reply)
    assert "bad key ***" in reply.error_detail


def test_every_kind_has_a_label_and_an_outcome():
    assert set(LABELS) == set(ErrorKind)
    assert {o.value for o in Outcome} == {"ok"} | {k.value for k in ErrorKind} - {"not_configured"}
    assert str(LLMError(ErrorKind.AUTH_FAILED, "HTTP 401")) == "密钥无效：HTTP 401"
