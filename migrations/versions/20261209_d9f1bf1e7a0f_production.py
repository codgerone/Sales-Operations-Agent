"""production

Revision ID: d9f1bf1e7a0f
Revises: 9806014c6a39
Create Date: 2026-12-09 05:07:51.665767+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9f1bf1e7a0f"
down_revision: str | Sequence[str] | None = "9806014c6a39"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "production_order",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("production_no", sa.Text(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("required_by", sa.Date(), nullable=True),
        sa.Column("completed_on", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(production_no) <> ''", name=op.f("ck_production_order_production_no_not_blank")
        ),
        sa.CheckConstraint(
            "completed_on >= issued_on", name=op.f("ck_production_order_completed_after_issued")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_production_order_project_id_project"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_production_order")),
        sa.UniqueConstraint("production_no", name=op.f("uq_production_order_production_no")),
    )
    op.create_index(
        op.f("ix_production_order_project_id"), "production_order", ["project_id"], unique=False
    )
    op.create_table(
        "production_line",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("production_order_id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("spec_note", sa.Text(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_production_line_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["product.id"],
            name=op.f("fk_production_line_product_id_product"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["production_order_id"],
            ["production_order.id"],
            name=op.f("fk_production_line_production_order_id_production_order"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_production_line")),
    )
    op.create_index(
        op.f("ix_production_line_product_id"), "production_line", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_production_line_production_order_id"),
        "production_line",
        ["production_order_id"],
        unique=False,
    )
    op.create_table(
        "production_allocation",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("production_line_id", sa.BigInteger(), nullable=False),
        sa.Column("order_delivery_line_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_production_allocation_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["order_delivery_line_id"],
            ["order_delivery_line.id"],
            name="fk_production_allocation_order_delivery_line",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["production_line_id"],
            ["production_line.id"],
            name=op.f("fk_production_allocation_production_line_id_production_line"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_production_allocation")),
        sa.UniqueConstraint(
            "production_line_id",
            "order_delivery_line_id",
            name="uq_production_allocation_line_pair",
        ),
    )
    op.create_index(
        op.f("ix_production_allocation_order_delivery_line_id"),
        "production_allocation",
        ["order_delivery_line_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_production_allocation_order_delivery_line_id"), table_name="production_allocation"
    )
    op.drop_table("production_allocation")
    op.drop_index(op.f("ix_production_line_production_order_id"), table_name="production_line")
    op.drop_index(op.f("ix_production_line_product_id"), table_name="production_line")
    op.drop_table("production_line")
    op.drop_index(op.f("ix_production_order_project_id"), table_name="production_order")
    op.drop_table("production_order")
