"""调用层：查缓存 → 发请求 → 校验 → 不合格时带着错误重试一次 → 记录。

记录用自己的会话、单独提交：业务事务回滚时，已经花掉的钱仍有记录。
不要在业务事务中调用：一次调用要几秒到几十秒，会一直占着连接与锁。先拿到结果，再开短事务写入。
"""

import hashlib
import json
import time
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sales_ops.config import Settings
from sales_ops.llm.errors import ErrorKind, LLMError, Outcome
from sales_ops.llm.models import LLMAttempt, LLMCall
from sales_ops.llm.provider import (
    LLMRequest,
    OpenRouterProvider,
    Provider,
    Reply,
    map_strings,
)
from sales_ops.llm.schema import output_schema

T = TypeVar("T", bound=BaseModel)

MAX_ATTEMPTS = 2  # 只有不符合结构时才有第二次

RETRY_MESSAGE = """上面的输出不符合要求：
{problems}
请只修正这些问题，重新输出完整结果。原文没有写的仍填 null。"""


@dataclass(frozen=True)
class LLMTask(Generic[T]):
    """一种任务：开发者写死的部分。

    system、user 中的固定文字、output（含字段说明）任何一处改动，都要提升 prompt_version。
    """

    name: str
    prompt_version: str
    system: str
    output: type[T]
    reasoning_effort: str
    max_tokens: int  # 含推理的 token；太小会得到 truncated
    temperature: float | None = None


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    """成功的结果。花费与 token 是这次调用各次尝试之和；来自缓存时没有尝试，都是 0。"""

    data: T
    call_id: int
    cached: bool
    attempts: int
    cost_usd: Decimal
    input_tokens: int
    output_tokens: int
    duration_ms: int


class LLMClient:
    def __init__(self, provider: Provider, sessions: sessionmaker[Session], model: str):
        """sessions 由调用方传入：测试传绑定到测试连接的工厂，记录随测试一起回滚。"""
        self._provider = provider
        self._sessions = sessions
        self._model = model

    def run(self, task: LLMTask[T], user: str, *, refresh: bool = False) -> LLMResult[T]:
        """执行一次任务；user 是 user 消息的全文。拿不到合格的结果时抛 `LLMError`。

        完全相同的请求成功过时直接沿用那次的结果；refresh=True 时不查缓存，重新调用。
        """
        request = LLMRequest(
            model=self._model,
            messages=(
                {"role": "system", "content": task.system},
                {"role": "user", "content": user},
            ),
            schema_name=task.output.__name__,
            schema=output_schema(task.output),
            reasoning_effort=task.reasoning_effort,
            max_tokens=task.max_tokens,
            temperature=task.temperature,
        )
        call = LLMCall(
            task=task.name,
            prompt_version=task.prompt_version,
            cache_key=cache_key(self._provider.payload(request)),
        )
        hit = None if refresh else self._find_cached(call.cache_key, task.output)
        if hit:
            call.cached_attempt_id, data = hit
            call.outcome = Outcome.OK
            self._save(call)
            return LLMResult(data, call.id, True, 0, Decimal(0), 0, 0, 0)

        if not self._provider.configured:
            raise LLMError(ErrorKind.NOT_CONFIGURED)
        self._save(call)  # 先提交再发请求：程序中断时，这次调用显示为未完成
        return self._attempt_until_valid(task, request, call)

    def _find_cached(self, key: str, output: type[T]) -> tuple[int, T] | None:
        """最近一次请求相同、当时成功的尝试：（尝试的 id, 校验过的对象）。

        用当前的结构再校验一遍：校验器可能变严了，而发给模型的 Schema 没变，键也就没变。
        """
        latest = (
            select(LLMAttempt.id, LLMAttempt.response)
            .join(LLMCall, LLMCall.id == LLMAttempt.call_id)
            .where(
                LLMCall.cache_key == key,
                LLMCall.outcome == Outcome.OK,
                LLMAttempt.outcome == Outcome.OK,
            )
            .order_by(LLMCall.id.desc())
            .limit(1)
        )
        with self._sessions() as s:
            row = s.execute(latest).first()
        if row is None:
            return None
        data, _ = _validate(output, self._provider.read(row.response).content or "")
        return None if data is None else (row.id, data)

    def _attempt_until_valid(
        self, task: LLMTask[T], request: LLMRequest, call: LLMCall
    ) -> LLMResult[T]:
        attempts: list[LLMAttempt] = []
        while True:
            payload = self._provider.payload(request)
            started = time.monotonic()
            reply = self._provider.send(payload)
            duration_ms = round((time.monotonic() - started) * 1000)

            data = None
            if reply.error is None:
                data, problems = _validate(task.output, reply.content)
                if data is None:
                    reply = replace(reply, error=ErrorKind.INVALID_OUTPUT, error_detail=problems)

            attempts.append(_attempt_row(call.id, len(attempts) + 1, payload, reply, duration_ms))
            retry = reply.error is ErrorKind.INVALID_OUTPUT and len(attempts) < MAX_ATTEMPTS
            if not retry:
                call.outcome = attempts[-1].outcome
            self._save(attempts[-1], call)

            if data is not None:
                return LLMResult(
                    data=data,
                    call_id=call.id,
                    cached=False,
                    attempts=len(attempts),
                    cost_usd=sum((a.cost_usd or Decimal(0) for a in attempts), Decimal(0)),
                    input_tokens=sum(a.input_tokens or 0 for a in attempts),
                    output_tokens=sum(a.output_tokens or 0 for a in attempts),
                    duration_ms=sum(a.duration_ms for a in attempts),
                )
            if not retry:
                raise LLMError(reply.error, reply.error_detail, call.id)
            request = _with_problems(request, reply)

    def _save(self, *rows: Any) -> None:
        """在单独的短事务中写入并提交。"""
        with self._sessions() as s, s.begin():
            s.add_all(rows)


def create_client(settings: Settings, sessions: sessionmaker[Session]) -> LLMClient:
    provider = OpenRouterProvider(settings.openrouter_api_key, settings.llm_data_collection)
    return LLMClient(provider, sessions, settings.llm_model)


def cache_key(payload: dict[str, Any]) -> str:
    """实际发出的请求整体的哈希：不手工挑字段，漏掉一项会悄悄返回旧结果。"""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _validate(output: type[T], content: str) -> tuple[T | None, str]:
    """（合格的对象, 空）或（None, 每行一个问题）。"""
    try:
        return output.model_validate_json(content), ""
    except ValidationError as exc:
        lines = [
            f"- {'.'.join(map(str, e['loc'])) or '整体'}：{e['msg']}"
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        return None, "\n".join(lines)


def _with_problems(request: LLMRequest, reply: Reply) -> LLMRequest:
    """重试的请求：原来的消息不动，后面附上模型的输出与问题清单。"""
    retry = RETRY_MESSAGE.format(problems=reply.error_detail)
    return replace(
        request,
        messages=(
            *request.messages,
            {"role": "assistant", "content": reply.content},
            {"role": "user", "content": retry},
        ),
    )


def _attempt_row(
    call_id: int, attempt_no: int, payload: dict[str, Any], reply: Reply, duration_ms: int
) -> LLMAttempt:
    return LLMAttempt(
        call_id=call_id,
        attempt_no=attempt_no,
        model=payload["model"],
        served_model=reply.served_model,
        served_by=reply.served_by,
        request=map_strings(payload, _storable),
        response=map_strings(reply.response, _storable),
        outcome=Outcome(reply.error or "ok"),
        error_detail=map_strings(reply.error_detail, _storable),
        input_tokens=reply.input_tokens,
        cached_input_tokens=reply.cached_input_tokens,
        output_tokens=reply.output_tokens,
        reasoning_tokens=reply.reasoning_tokens,
        cost_usd=reply.cost_usd,
        duration_ms=duration_ms,
    )


def _storable(text: str) -> str:
    """PostgreSQL 的文本与 JSONB 存不了 NUL 字符（文件解析出的文字中可能有）。

    钱已经花了，记录不能因为它写不进去。
    """
    return text.replace("\x00", "\ufffd")
