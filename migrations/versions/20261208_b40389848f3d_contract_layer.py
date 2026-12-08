"""contract layer: contract, version, change, item, delivery, delivery line, payment term

Revision ID: b40389848f3d
Revises: 3ebdd5feebe6
Create Date: 2026-12-08 04:48:42.944984+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b40389848f3d"
down_revision: str | Sequence[str] | None = "3ebdd5feebe6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_no", sa.Text(), nullable=True),
        sa.Column("country", sa.CHAR(length=3), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("incoterm", sa.Text(), nullable=True),
        sa.Column("delivery_place", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(contract_no) <> ''", name=op.f("ck_contract_contract_no_not_blank")
        ),
        sa.CheckConstraint(
            "incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_contract_incoterm_enum"),
        ),
        sa.CheckConstraint("total_amount >= 0", name=op.f("ck_contract_total_amount_non_negative")),
        sa.CheckConstraint("valid_until >= valid_from", name=op.f("ck_contract_valid_range")),
        sa.ForeignKeyConstraint(
            ["country"],
            ["country.code"],
            name=op.f("fk_contract_country_country"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["currency"],
            ["currency.code"],
            name=op.f("fk_contract_currency_currency"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_contract_customer_id_customer"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_contract_project_id_project"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract")),
        sa.UniqueConstraint(
            "customer_id", "contract_no", name=op.f("uq_contract_customer_id_contract_no")
        ),
    )
    op.create_index(op.f("ix_contract_country"), "contract", ["country"], unique=False)
    op.create_index(op.f("ix_contract_currency"), "contract", ["currency"], unique=False)
    op.create_index(op.f("ix_contract_project_id"), "contract", ["project_id"], unique=False)
    op.create_table(
        "contract_version",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("doc_no", sa.Text(), nullable=True),
        sa.Column("doc_title", sa.Text(), nullable=True),
        sa.Column("signed_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(doc_no) <> ''", name=op.f("ck_contract_version_doc_no_not_blank")
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["contract.id"],
            name=op.f("fk_contract_version_contract_id_contract"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_version")),
        sa.UniqueConstraint("contract_id", "id", name=op.f("uq_contract_version_contract_id_id")),
        sa.UniqueConstraint(
            "contract_id", "version_no", name=op.f("uq_contract_version_contract_id_version_no")
        ),
    )
    op.create_table(
        "contract_change",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_version_id", sa.BigInteger(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("row_id", sa.BigInteger(), nullable=False),
        sa.Column("change_type", sa.Text(), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "change_type <> 'added' OR before IS NULL",
            name=op.f("ck_contract_change_added_without_before"),
        ),
        sa.CheckConstraint(
            "change_type <> 'removed' OR after IS NULL",
            name=op.f("ck_contract_change_removed_without_after"),
        ),
        sa.CheckConstraint(
            "change_type IN ('added', 'modified', 'removed')",
            name=op.f("ck_contract_change_change_type_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_version_id"],
            ["contract_version.id"],
            name=op.f("fk_contract_change_contract_version_id_contract_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_change")),
    )
    op.create_index(
        op.f("ix_contract_change_contract_version_id"),
        "contract_change",
        ["contract_version_id"],
        unique=False,
    )
    op.create_table(
        "contract_delivery",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("batch_no", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("due_anchor", sa.Text(), nullable=True),
        sa.Column("due_offset_days", sa.Integer(), nullable=True),
        sa.Column("anchor_payment_term_id", sa.BigInteger(), nullable=True),
        sa.Column("delivery_place", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(due_anchor IS NOT DISTINCT FROM 'payment_received') = (anchor_payment_term_id IS NOT NULL)",
            name=op.f("ck_contract_delivery_payment_anchor_has_term"),
        ),
        sa.CheckConstraint(
            "due_anchor IN ('contract_signed', 'order_issued', 'payment_received', 'shipped', 'arrived', 'delivered', 'installed', 'commissioned', 'accepted')",
            name=op.f("ck_contract_delivery_due_anchor_enum"),
        ),
        sa.CheckConstraint(
            "(due_anchor IS NULL) = (due_offset_days IS NULL)",
            name=op.f("ck_contract_delivery_due_anchor_with_days"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "version_id"],
            ["contract_version.contract_id", "contract_version.id"],
            name=op.f("fk_contract_delivery_contract_id_contract_version"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["contract.id"],
            name=op.f("fk_contract_delivery_contract_id_contract"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_delivery")),
        sa.UniqueConstraint(
            "contract_id", "batch_no", name=op.f("uq_contract_delivery_contract_id_batch_no")
        ),
        sa.UniqueConstraint("contract_id", "id", name=op.f("uq_contract_delivery_contract_id_id")),
    )
    op.create_index(
        op.f("ix_contract_delivery_anchor_payment_term_id"),
        "contract_delivery",
        ["anchor_payment_term_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contract_delivery_version_id"), "contract_delivery", ["version_id"], unique=False
    )
    op.create_table(
        "contract_item",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_contract_item_amount_non_negative")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_contract_item_quantity_positive")),
        sa.CheckConstraint(
            "unit_price >= 0", name=op.f("ck_contract_item_unit_price_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "version_id"],
            ["contract_version.contract_id", "contract_version.id"],
            name=op.f("fk_contract_item_contract_id_contract_version"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["contract.id"],
            name=op.f("fk_contract_item_contract_id_contract"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["product.id"],
            name=op.f("fk_contract_item_product_id_product"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_item")),
        sa.UniqueConstraint("contract_id", "id", name=op.f("uq_contract_item_contract_id_id")),
        sa.UniqueConstraint(
            "contract_id", "line_no", name=op.f("uq_contract_item_contract_id_line_no")
        ),
    )
    op.create_index(
        op.f("ix_contract_item_product_id"), "contract_item", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_contract_item_version_id"), "contract_item", ["version_id"], unique=False
    )
    op.create_table(
        "contract_delivery_line",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_delivery_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_item_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "quantity > 0", name=op.f("ck_contract_delivery_line_quantity_positive")
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "contract_delivery_id"],
            ["contract_delivery.contract_id", "contract_delivery.id"],
            name=op.f("fk_contract_delivery_line_contract_id_contract_delivery"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "contract_item_id"],
            ["contract_item.contract_id", "contract_item.id"],
            name=op.f("fk_contract_delivery_line_contract_id_contract_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_delivery_line")),
    )
    op.create_index(
        op.f("ix_contract_delivery_line_contract_delivery_id"),
        "contract_delivery_line",
        ["contract_delivery_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contract_delivery_line_contract_id"),
        "contract_delivery_line",
        ["contract_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contract_delivery_line_contract_item_id"),
        "contract_delivery_line",
        ["contract_item_id"],
        unique=False,
    )
    op.create_table(
        "contract_payment_term",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("payment_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("applies_to", sa.Text(), nullable=False),
        sa.Column("contract_delivery_id", sa.BigInteger(), nullable=True),
        sa.Column("amount_method", sa.Text(), nullable=False),
        sa.Column("percent", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("anchor_event", sa.Text(), nullable=True),
        sa.Column("offset_days", sa.Integer(), nullable=True),
        sa.Column("method", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(applies_to = 'one_batch') = (contract_delivery_id IS NOT NULL)",
            name=op.f("ck_contract_payment_term_one_batch_has_delivery"),
        ),
        sa.CheckConstraint(
            "amount_method <> 'fixed' OR amount IS NOT NULL",
            name=op.f("ck_contract_payment_term_fixed_method_has_amount"),
        ),
        sa.CheckConstraint(
            "amount_method <> 'percent' OR percent IS NOT NULL",
            name=op.f("ck_contract_payment_term_percent_method_has_percent"),
        ),
        sa.CheckConstraint(
            "amount_method IN ('percent', 'fixed', 'balance')",
            name=op.f("ck_contract_payment_term_amount_method_enum"),
        ),
        sa.CheckConstraint(
            "anchor_event IN ('contract_signed', 'order_issued', 'payment_received', 'shipped', 'arrived', 'delivered', 'installed', 'commissioned', 'accepted')",
            name=op.f("ck_contract_payment_term_anchor_event_enum"),
        ),
        sa.CheckConstraint(
            "applies_to IN ('each_order', 'each_batch', 'one_batch')",
            name=op.f("ck_contract_payment_term_applies_to_enum"),
        ),
        sa.CheckConstraint(
            "payment_type IN ('advance', 'pre_shipment', 'on_delivery', 'on_acceptance', 'progress', 'other')",
            name=op.f("ck_contract_payment_term_payment_type_enum"),
        ),
        sa.CheckConstraint(
            "(anchor_event IS NULL) = (offset_days IS NULL)",
            name=op.f("ck_contract_payment_term_anchor_with_days"),
        ),
        sa.CheckConstraint(
            "amount >= 0", name=op.f("ck_contract_payment_term_amount_non_negative")
        ),
        sa.CheckConstraint(
            "percent > 0 AND percent <= 100", name=op.f("ck_contract_payment_term_percent_range")
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "contract_delivery_id"],
            ["contract_delivery.contract_id", "contract_delivery.id"],
            name=op.f("fk_contract_payment_term_contract_id_contract_delivery"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_id", "version_id"],
            ["contract_version.contract_id", "contract_version.id"],
            name=op.f("fk_contract_payment_term_contract_id_contract_version"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["contract.id"],
            name=op.f("fk_contract_payment_term_contract_id_contract"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contract_payment_term")),
        sa.UniqueConstraint(
            "contract_id", "id", name=op.f("uq_contract_payment_term_contract_id_id")
        ),
        sa.UniqueConstraint(
            "contract_id", "seq", name=op.f("uq_contract_payment_term_contract_id_seq")
        ),
    )
    op.create_index(
        op.f("ix_contract_payment_term_contract_delivery_id"),
        "contract_payment_term",
        ["contract_delivery_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contract_payment_term_version_id"),
        "contract_payment_term",
        ["version_id"],
        unique=False,
    )
    # 批次与付款条款互相引用成环：两张表都建好后再加批次指向起算条款的外键。
    op.create_foreign_key(
        op.f("fk_contract_delivery_contract_id_contract_payment_term"),
        "contract_delivery",
        "contract_payment_term",
        ["contract_id", "anchor_payment_term_id"],
        ["contract_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_contract_delivery_contract_id_contract_payment_term"),
        "contract_delivery",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_contract_payment_term_version_id"), table_name="contract_payment_term")
    op.drop_index(
        op.f("ix_contract_payment_term_contract_delivery_id"), table_name="contract_payment_term"
    )
    op.drop_table("contract_payment_term")
    op.drop_index(
        op.f("ix_contract_delivery_line_contract_item_id"), table_name="contract_delivery_line"
    )
    op.drop_index(
        op.f("ix_contract_delivery_line_contract_id"), table_name="contract_delivery_line"
    )
    op.drop_index(
        op.f("ix_contract_delivery_line_contract_delivery_id"), table_name="contract_delivery_line"
    )
    op.drop_table("contract_delivery_line")
    op.drop_index(op.f("ix_contract_item_version_id"), table_name="contract_item")
    op.drop_index(op.f("ix_contract_item_product_id"), table_name="contract_item")
    op.drop_table("contract_item")
    op.drop_index(op.f("ix_contract_delivery_version_id"), table_name="contract_delivery")
    op.drop_index(
        op.f("ix_contract_delivery_anchor_payment_term_id"), table_name="contract_delivery"
    )
    op.drop_table("contract_delivery")
    op.drop_index(op.f("ix_contract_change_contract_version_id"), table_name="contract_change")
    op.drop_table("contract_change")
    op.drop_table("contract_version")
    op.drop_index(op.f("ix_contract_project_id"), table_name="contract")
    op.drop_index(op.f("ix_contract_currency"), table_name="contract")
    op.drop_index(op.f("ix_contract_country"), table_name="contract")
    op.drop_table("contract")
