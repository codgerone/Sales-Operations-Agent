"""llm_call：LLM 的调用与每次尝试

Revision ID: 657820e461c4
Revises: fcb84b379a76
Create Date: 2026-12-30 05:14:42.460639+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "657820e461c4"
down_revision: str | Sequence[str] | None = "fcb84b379a76"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


OUTCOMES = (
    "outcome IN ('ok', 'auth_failed', 'insufficient_credit', 'forbidden', 'invalid_request',"
    " 'timeout', 'rate_limited', 'provider_error', 'truncated', 'refused', 'empty_output',"
    " 'invalid_output')"
)


def upgrade() -> None:
    op.create_table(
        "llm_call",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("cache_key", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("cached_attempt_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "cached_attempt_id IS NULL OR outcome IS NOT DISTINCT FROM 'ok'",
            name=op.f("ck_llm_call_cached_is_ok"),
        ),
        sa.CheckConstraint(
            OUTCOMES,
            name=op.f("ck_llm_call_outcome_enum"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_call")),
    )
    op.create_index(op.f("ix_llm_call_cache_key"), "llm_call", ["cache_key"], unique=False)
    op.create_index(
        op.f("ix_llm_call_cached_attempt_id"), "llm_call", ["cached_attempt_id"], unique=False
    )
    op.create_table(
        "llm_attempt",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("call_id", sa.BigInteger(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("served_model", sa.Text(), nullable=True),
        sa.Column("served_by", sa.Text(), nullable=True),
        sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "response", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=8), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            OUTCOMES,
            name=op.f("ck_llm_attempt_outcome_enum"),
        ),
        sa.CheckConstraint("attempt_no >= 1", name=op.f("ck_llm_attempt_attempt_no_from_one")),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["llm_call.id"],
            name=op.f("fk_llm_attempt_call_id_llm_call"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_attempt")),
        sa.UniqueConstraint(
            "call_id", "attempt_no", name=op.f("uq_llm_attempt_call_id_attempt_no")
        ),
    )
    op.create_index(
        "uq_llm_attempt_call_id_ok",
        "llm_attempt",
        ["call_id"],
        unique=True,
        postgresql_where=sa.text("outcome = 'ok'"),
    )
    # 两张表互相引用成环：都建好后再加调用指向尝试的外键。
    op.create_foreign_key(
        op.f("fk_llm_call_cached_attempt_id_llm_attempt"),
        "llm_call",
        "llm_attempt",
        ["cached_attempt_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_llm_call_cached_attempt_id_llm_attempt"), "llm_call", type_="foreignkey"
    )
    op.drop_index(
        "uq_llm_attempt_call_id_ok",
        table_name="llm_attempt",
        postgresql_where=sa.text("outcome = 'ok'"),
    )
    op.drop_table("llm_attempt")
    op.drop_index(op.f("ix_llm_call_cached_attempt_id"), table_name="llm_call")
    op.drop_index(op.f("ix_llm_call_cache_key"), table_name="llm_call")
    op.drop_table("llm_call")
