"""project and product

Revision ID: 3ebdd5feebe6
Revises: 5a9323a40318
Create Date: 2026-12-08 04:46:54.902981+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3ebdd5feebe6"
down_revision: str | Sequence[str] | None = "5a9323a40318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "product",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("product_type", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("btrim(model) <> ''", name=op.f("ck_product_model_not_blank")),
        sa.CheckConstraint(
            "product_type IN ('goods', 'software', 'service', 'engineering')",
            name=op.f("ck_product_product_type_enum"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product")),
        sa.UniqueConstraint("model", name=op.f("uq_product_model")),
    )
    op.create_table(
        "project",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("awaiting", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "awaiting IN ('contract', 'order')", name=op.f("ck_project_awaiting_enum")
        ),
        sa.CheckConstraint("btrim(code) <> ''", name=op.f("ck_project_code_not_blank")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project")),
        sa.UniqueConstraint("code", name=op.f("uq_project_code")),
    )


def downgrade() -> None:
    op.drop_table("project")
    op.drop_table("product")
