"""audit：审计的操作表与记录变化表

Revision ID: fcb84b379a76
Revises: c1267a7ba199
Create Date: 2026-12-29 06:30:20.677249+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "fcb84b379a76"
down_revision: str | Sequence[str] | None = "c1267a7ba199"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_operation",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("path IN ('manual')", name=op.f("ck_audit_operation_path_enum")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_operation")),
    )
    op.create_table(
        "audit_change",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("operation_id", sa.BigInteger(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("row_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column(
            "before", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "after", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(action = 'create') = (before IS NULL)",
            name=op.f("ck_audit_change_create_without_before"),
        ),
        sa.CheckConstraint(
            "(action = 'delete') = (after IS NULL)",
            name=op.f("ck_audit_change_delete_without_after"),
        ),
        sa.CheckConstraint(
            "action IN ('create', 'update', 'delete')", name=op.f("ck_audit_change_action_enum")
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["audit_operation.id"],
            name=op.f("fk_audit_change_operation_id_audit_operation"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_change")),
    )
    op.create_index(
        op.f("ix_audit_change_operation_id"), "audit_change", ["operation_id"], unique=False
    )
    op.create_index(
        op.f("ix_audit_change_table_name_audit_change_row_id"),
        "audit_change",
        ["table_name", "row_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_audit_change_table_name_audit_change_row_id"), table_name="audit_change")
    op.drop_index(op.f("ix_audit_change_operation_id"), table_name="audit_change")
    op.drop_table("audit_change")
    op.drop_table("audit_operation")
