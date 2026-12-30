"""LLM 调用的记录：docs/system-model.mmd 中的两张表。

- `llm_call`：业务代码要一次结果，一行。命中缓存也有一行。
- `llm_attempt`：真正向模型发一次请求，一行。花费与 token 只在这里。

缓存就是以前成功的记录，不另建表。除 `llm_call.outcome` 外只插入、不修改；先后按 id 判断。
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sales_ops.db import Base, enum_check
from sales_ops.llm.errors import Outcome

USD = Numeric(12, 8)  # 单次不到 1 美分


class LLMCall(Base):
    __tablename__ = "llm_call"
    __table_args__ = (
        enum_check("outcome", Outcome),
        # 结果为空时 `outcome = 'ok'` 得到 NULL，CHECK 会放行，所以用 IS NOT DISTINCT FROM
        CheckConstraint(
            "cached_attempt_id IS NULL OR outcome IS NOT DISTINCT FROM 'ok'",
            name="cached_is_ok",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    task: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    cache_key: Mapped[str] = mapped_column(Text, index=True)
    outcome: Mapped[str | None] = mapped_column(Text)  # 空 = 未完成
    # 两张表互相引用：建好两张表后再加这个外键
    cached_attempt_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("llm_attempt.id", ondelete="RESTRICT", use_alter=True), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LLMAttempt(Base):
    __tablename__ = "llm_attempt"
    __table_args__ = (
        UniqueConstraint("call_id", "attempt_no"),
        enum_check("outcome", Outcome),
        CheckConstraint("attempt_no >= 1", name="attempt_no_from_one"),
        # 一次调用最多一次成功
        Index(
            "uq_llm_attempt_call_id_ok",
            "call_id",
            unique=True,
            postgresql_where=text("outcome = 'ok'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    call_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("llm_call.id", ondelete="RESTRICT"))
    attempt_no: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(Text)
    served_model: Mapped[str | None] = mapped_column(Text)
    served_by: Mapped[str | None] = mapped_column(Text)
    request: Mapped[dict] = mapped_column(JSONB)
    # none_as_null：没收到响应时存 SQL 的 NULL，不是 JSON 的 null
    response: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    outcome: Mapped[str] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
