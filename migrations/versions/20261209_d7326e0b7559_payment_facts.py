"""payment facts

Revision ID: d7326e0b7559
Revises: da16ca939df5
Create Date: 2026-12-09 05:10:44.669906+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7326e0b7559"
down_revision: str | Sequence[str] | None = "da16ca939df5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payment_receipt",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("bank_ref", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payment_receipt_amount_positive")),
        sa.ForeignKeyConstraint(
            ["currency"],
            ["currency.code"],
            name=op.f("fk_payment_receipt_currency_currency"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_payment_receipt_customer_id_customer"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_receipt")),
    )
    op.create_index(
        op.f("ix_payment_receipt_currency"), "payment_receipt", ["currency"], unique=False
    )
    op.create_index(
        op.f("ix_payment_receipt_customer_id"), "payment_receipt", ["customer_id"], unique=False
    )
    op.create_table(
        "payment_request",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_payment_node_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_on", sa.Date(), nullable=False),
        sa.Column("invoice_no", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["order_payment_node_id"],
            ["order_payment_node.id"],
            name=op.f("fk_payment_request_order_payment_node_id_order_payment_node"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_request")),
    )
    op.create_index(
        op.f("ix_payment_request_order_payment_node_id"),
        "payment_request",
        ["order_payment_node_id"],
        unique=False,
    )
    op.create_table(
        "receipt_allocation",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("order_payment_node_id", sa.BigInteger(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_receipt_allocation_amount_positive")),
        sa.ForeignKeyConstraint(
            ["order_payment_node_id"],
            ["order_payment_node.id"],
            name=op.f("fk_receipt_allocation_order_payment_node_id_order_payment_node"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id"],
            ["payment_receipt.id"],
            name=op.f("fk_receipt_allocation_receipt_id_payment_receipt"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_receipt_allocation")),
        sa.UniqueConstraint(
            "receipt_id",
            "order_payment_node_id",
            name=op.f("uq_receipt_allocation_receipt_id_order_payment_node_id"),
        ),
    )
    op.create_index(
        op.f("ix_receipt_allocation_order_payment_node_id"),
        "receipt_allocation",
        ["order_payment_node_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_receipt_allocation_order_payment_node_id"), table_name="receipt_allocation"
    )
    op.drop_table("receipt_allocation")
    op.drop_index(op.f("ix_payment_request_order_payment_node_id"), table_name="payment_request")
    op.drop_table("payment_request")
    op.drop_index(op.f("ix_payment_receipt_customer_id"), table_name="payment_receipt")
    op.drop_index(op.f("ix_payment_receipt_currency"), table_name="payment_receipt")
    op.drop_table("payment_receipt")
