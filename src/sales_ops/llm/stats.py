"""按任务统计 LLM 调用：次数、结果、token、花费、耗时。"""

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sales_ops.llm.errors import Outcome
from sales_ops.llm.models import LLMAttempt, LLMCall


@dataclass
class TaskStats:
    task: str
    calls: int = 0
    succeeded: int = 0  # 调用模型后成功，不含命中缓存
    cached: int = 0
    unfinished: int = 0  # 程序中断，没有结果
    failed: dict[str, int] = field(default_factory=dict)  # 失败的种类 → 次数
    attempts: int = 0  # 真正发出的请求
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    duration_ms: int = 0  # 各次请求之和


def stats_by_task(s: Session) -> list[TaskStats]:
    """调用与尝试分开查询：直接连接两张表，重试过的调用会被数多次。"""
    found: dict[str, TaskStats] = {}

    cached = LLMCall.cached_attempt_id.is_not(None)
    calls = (
        select(LLMCall.task, LLMCall.outcome, cached, func.count())
        .group_by(LLMCall.task, LLMCall.outcome, cached)
        .order_by(LLMCall.task, LLMCall.outcome)
    )
    for task, outcome, is_cached, n in s.execute(calls):
        stats = found.setdefault(task, TaskStats(task))
        stats.calls += n
        if outcome is None:
            stats.unfinished += n
        elif is_cached:
            stats.cached += n
        elif outcome == Outcome.OK:
            stats.succeeded += n
        else:
            stats.failed[outcome] = n

    attempts = (
        select(
            LLMCall.task,
            func.count(),
            func.coalesce(func.sum(LLMAttempt.input_tokens), 0),
            func.coalesce(func.sum(LLMAttempt.output_tokens), 0),
            func.coalesce(func.sum(LLMAttempt.cost_usd), 0),
            func.sum(LLMAttempt.duration_ms),
        )
        .join(LLMCall, LLMCall.id == LLMAttempt.call_id)
        .group_by(LLMCall.task)
    )
    for task, n, input_tokens, output_tokens, cost, duration in s.execute(attempts):
        stats = found[task]
        stats.attempts = n
        stats.input_tokens, stats.output_tokens = input_tokens, output_tokens
        stats.cost_usd, stats.duration_ms = cost, duration
    return list(found.values())
