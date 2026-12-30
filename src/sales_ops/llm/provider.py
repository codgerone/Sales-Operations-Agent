"""提供方：发出一次请求，把响应转换成统一的 `Reply`。

只转换事实：缓存、按结构校验、重试、记录都在 `client.py`，换提供方时不用重写。
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Protocol

import httpx2
import openai
from pydantic import SecretStr

from sales_ops.llm.errors import ErrorKind

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class LLMRequest:
    """一次请求的内容，与提供方无关。"""

    model: str
    messages: tuple[dict[str, str], ...]
    schema_name: str
    schema: dict[str, Any]
    reasoning_effort: str
    max_tokens: int
    temperature: float | None = None  # 有些模型不接受，默认不传


@dataclass(frozen=True)
class Reply:
    """一次请求的结果。`error` 为空时 `content` 一定有内容，但还没有按结构校验。"""

    error: ErrorKind | None = None
    error_detail: str | None = None
    content: str | None = None
    response: dict[str, Any] | None = None  # 原始响应；没收到时为空
    served_model: str | None = None
    served_by: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: Decimal | None = None


class Provider(Protocol):
    configured: bool

    def payload(self, request: LLMRequest) -> dict[str, Any]:
        """实际发出的请求体，不含密钥。缓存键与调用记录都用它。"""

    def send(self, payload: dict[str, Any]) -> Reply:
        """发出请求。服务方的失败写在 `Reply.error` 中，不抛异常。"""

    def read(self, response: dict[str, Any]) -> Reply:
        """解读一份原始响应；命中缓存时用它读取以前存下的响应。"""


class OpenRouterProvider:
    def __init__(
        self,
        api_key: SecretStr | None,
        data_collection: str,
        http_client: httpx2.Client | None = None,
    ):
        self.configured = api_key is not None
        self._data_collection = data_collection
        self._key = api_key.get_secret_value() if api_key else ""
        self._client = openai.OpenAI(
            # 没有密钥时给占位值：不会用它发请求，但库在构造时要求非空
            api_key=self._key or "not-configured",
            base_url=OPENROUTER_BASE_URL,
            timeout=TIMEOUT_SECONDS,
            max_retries=0,  # 库自带的重试不会留下记录
            http_client=http_client,
        )

    def payload(self, request: LLMRequest) -> dict[str, Any]:
        payload = {
            "model": request.model,
            "messages": list(request.messages),
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "strict": True,
                    "schema": request.schema,
                },
            },
            "reasoning": {"effort": request.reasoning_effort},
            "max_tokens": request.max_tokens,
            "provider": {
                # 只选支持全部参数的服务方，否则可能悄悄忽略 response_format
                "require_parameters": True,
                "data_collection": self._data_collection,
            },
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        return payload

    def send(self, payload: dict[str, Any]) -> Reply:
        reply = self._send(payload)
        # 报错中可能回显密钥
        return replace(
            reply,
            error_detail=map_strings(reply.error_detail, self._mask),
            response=map_strings(reply.response, self._mask),
        )

    def _mask(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _send(self, payload: dict[str, Any]) -> Reply:
        rest = {k: v for k, v in payload.items() if k not in ("model", "messages")}
        try:
            raw = self._client.chat.completions.with_raw_response.create(
                model=payload["model"], messages=payload["messages"], extra_body=rest
            )
        except openai.APIStatusError as exc:
            body = _json_object(exc.response.text)
            detail = f"HTTP {exc.status_code}：{_error_message(body) or exc.message}"
            return Reply(error=_kind_of_status(exc.status_code), error_detail=detail, response=body)
        except openai.APIConnectionError as exc:  # 含 APITimeoutError
            return Reply(error=ErrorKind.TIMEOUT, error_detail=str(exc.__cause__ or exc))

        response = _json_object(raw.http_response.text)
        if response is None:
            return Reply(error=ErrorKind.PROVIDER_ERROR, error_detail="响应不是 JSON 对象")
        return self.read(response)

    def read(self, response: dict[str, Any]) -> Reply:
        """先看错误，再看停止原因，最后看有没有内容。"""
        usage = response.get("usage") or {}
        cost = usage.get("cost")
        reply = Reply(
            response=response,
            served_model=response.get("model"),
            served_by=response.get("provider"),
            input_tokens=usage.get("prompt_tokens"),
            cached_input_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            output_tokens=usage.get("completion_tokens"),
            reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            cost_usd=None if cost is None else Decimal(str(cost)),
        )

        def failed(kind: ErrorKind, detail: str) -> Reply:
            return replace(reply, error=kind, error_detail=detail)

        choices = response.get("choices") or []
        choice = choices[0] if choices else {}
        # 服务方先返回了 200 再失败时，错误在响应体里
        for part in (response, choice):
            if part.get("error"):
                return failed(ErrorKind.PROVIDER_ERROR, _error_message(part) or "没有说明")
        if not choice:
            return failed(ErrorKind.PROVIDER_ERROR, "响应中没有 choices")

        message = choice.get("message") or {}
        reason = choice.get("finish_reason")
        if reason == "error":
            return failed(ErrorKind.PROVIDER_ERROR, "停止原因为 error")
        if reason == "length":
            return failed(ErrorKind.TRUNCATED, f"已输出 {reply.output_tokens} 个 token")
        if reason == "content_filter" or message.get("refusal"):
            return failed(ErrorKind.REFUSED, message.get("refusal") or "停止原因为内容过滤")
        content = message.get("content")
        if not content or not content.strip():
            return failed(ErrorKind.EMPTY_OUTPUT, f"停止原因为 {reason}")
        return replace(reply, content=content)


def _kind_of_status(status: int) -> ErrorKind:
    known = {
        401: ErrorKind.AUTH_FAILED,
        402: ErrorKind.INSUFFICIENT_CREDIT,
        403: ErrorKind.FORBIDDEN,
        408: ErrorKind.TIMEOUT,
        429: ErrorKind.RATE_LIMITED,
    }
    if status in known:
        return known[status]
    return ErrorKind.PROVIDER_ERROR if status >= 500 else ErrorKind.INVALID_REQUEST


def _json_object(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _error_message(body: dict[str, Any] | None) -> str | None:
    """`{"error": {"message": …}}` 中的说明；服务方的原始报错在 metadata 中，一并带上。"""
    error = (body or {}).get("error")
    if not isinstance(error, dict):
        return str(error) if error else None
    raw = (error.get("metadata") or {}).get("raw")
    return "；".join(str(part) for part in (error.get("message"), raw) if part) or None


def map_strings(value: Any, change: Callable[[str], str]) -> Any:
    """对 JSON 值中的每个字符串（不含键）执行 change。"""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {k: map_strings(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [map_strings(v, change) for v in value]
    return value
