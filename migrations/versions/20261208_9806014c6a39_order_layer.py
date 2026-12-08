"""order layer: customer order, version, change, item, delivery, delivery line, payment node

Revision ID: 9806014c6a39
Revises: b40389848f3d
Create Date: 2026-12-08 04:51:41.808090+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9806014c6a39"
down_revision: str | Sequence[str] | None = "b40389848f3d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customer_order",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("order_no", sa.Text(), nullable=True),
        sa.Column("country", sa.CHAR(length=3), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("incoterm", sa.Text(), nullable=True),
        sa.Column("delivery_place", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(order_no) <> ''", name=op.f("ck_customer_order_order_no_not_blank")
        ),
        sa.CheckConstraint(
            "incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_customer_order_incoterm_enum"),
        ),
        sa.CheckConstraint(
            "kind <> 'contract' OR (order_no IS NULL AND contract_id IS NOT NULL)",
            name=op.f("ck_customer_order_contract_kind_fields"),
        ),
        sa.CheckConstraint(
            "kind IN ('customer', 'contract')", name=op.f("ck_customer_order_kind_enum")
        ),
        sa.CheckConstraint(
            "total_amount >= 0", name=op.f("ck_customer_order_total_amount_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["contract.id"],
            name=op.f("fk_customer_order_contract_id_contract"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["country"],
            ["country.code"],
            name=op.f("fk_customer_order_country_country"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["currency"],
            ["currency.code"],
            name=op.f("fk_customer_order_currency_currency"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_customer_order_customer_id_customer"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_customer_order_project_id_project"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_order")),
        sa.UniqueConstraint(
            "customer_id", "order_no", name=op.f("uq_customer_order_customer_id_order_no")
        ),
    )
    op.create_index(
        op.f("ix_customer_order_contract_id"), "customer_order", ["contract_id"], unique=False
    )
    op.create_index(op.f("ix_customer_order_country"), "customer_order", ["country"], unique=False)
    op.create_index(
        op.f("ix_customer_order_currency"), "customer_order", ["currency"], unique=False
    )
    op.create_index(
        op.f("ix_customer_order_project_id"), "customer_order", ["project_id"], unique=False
    )
    op.create_table(
        "order_version",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("doc_ref", sa.Text(), nullable=True),
        sa.Column("issued_date", sa.Date(), nullable=True),
        sa.Column("contract_version_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("btrim(doc_ref) <> ''", name=op.f("ck_order_version_doc_ref_not_blank")),
        sa.ForeignKeyConstraint(
            ["contract_version_id"],
            ["contract_version.id"],
            name=op.f("fk_order_version_contract_version_id_contract_version"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["customer_order.id"],
            name=op.f("fk_order_version_order_id_customer_order"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_version")),
        sa.UniqueConstraint("order_id", "id", name=op.f("uq_order_version_order_id_id")),
        sa.UniqueConstraint(
            "order_id", "version_no", name=op.f("uq_order_version_order_id_version_no")
        ),
    )
    op.create_index(
        op.f("ix_order_version_contract_version_id"),
        "order_version",
        ["contract_version_id"],
        unique=False,
    )
    op.create_table(
        "order_change",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_version_id", sa.BigInteger(), nullable=False),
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
            name=op.f("ck_order_change_added_without_before"),
        ),
        sa.CheckConstraint(
            "change_type <> 'removed' OR after IS NULL",
            name=op.f("ck_order_change_removed_without_after"),
        ),
        sa.CheckConstraint(
            "change_type IN ('added', 'modified', 'removed')",
            name=op.f("ck_order_change_change_type_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["order_version_id"],
            ["order_version.id"],
            name=op.f("fk_order_change_order_version_id_order_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_change")),
    )
    op.create_index(
        op.f("ix_order_change_order_version_id"), "order_change", ["order_version_id"], unique=False
    )
    op.create_table(
        "order_delivery",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_delivery_id", sa.BigInteger(), nullable=True),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("batch_no", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("due_anchor", sa.Text(), nullable=True),
        sa.Column("due_offset_days", sa.Integer(), nullable=True),
        sa.Column("anchor_payment_node_id", sa.BigInteger(), nullable=True),
        sa.Column("delivery_place", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(due_anchor IS NOT DISTINCT FROM 'payment_received') = (anchor_payment_node_id IS NOT NULL)",
            name=op.f("ck_order_delivery_payment_anchor_has_node"),
        ),
        sa.CheckConstraint(
            "due_anchor IN ('contract_signed', 'order_issued', 'payment_received', 'shipped', 'arrived', 'delivered', 'installed', 'commissioned', 'accepted')",
            name=op.f("ck_order_delivery_due_anchor_enum"),
        ),
        sa.CheckConstraint(
            "source IN ('order', 'contract', 'contract_and_order')",
            name=op.f("ck_order_delivery_source_enum"),
        ),
        sa.CheckConstraint(
            "(due_anchor IS NULL) = (due_offset_days IS NULL)",
            name=op.f("ck_order_delivery_due_anchor_with_days"),
        ),
        sa.ForeignKeyConstraint(
            ["contract_delivery_id"],
            ["contract_delivery.id"],
            name=op.f("fk_order_delivery_contract_delivery_id_contract_delivery"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "version_id"],
            ["order_version.order_id", "order_version.id"],
            name=op.f("fk_order_delivery_order_id_order_version"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["customer_order.id"],
            name=op.f("fk_order_delivery_order_id_customer_order"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_delivery")),
        sa.UniqueConstraint(
            "order_id", "batch_no", name=op.f("uq_order_delivery_order_id_batch_no")
        ),
        sa.UniqueConstraint("order_id", "id", name=op.f("uq_order_delivery_order_id_id")),
    )
    op.create_index(
        op.f("ix_order_delivery_anchor_payment_node_id"),
        "order_delivery",
        ["anchor_payment_node_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_delivery_contract_delivery_id"),
        "order_delivery",
        ["contract_delivery_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_delivery_version_id"), "order_delivery", ["version_id"], unique=False
    )
    op.create_table(
        "order_item",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_item_id", sa.BigInteger(), nullable=True),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('order', 'contract', 'contract_and_order')",
            name=op.f("ck_order_item_source_enum"),
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_order_item_amount_non_negative")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_order_item_quantity_positive")),
        sa.CheckConstraint("unit_price >= 0", name=op.f("ck_order_item_unit_price_non_negative")),
        sa.ForeignKeyConstraint(
            ["contract_item_id"],
            ["contract_item.id"],
            name=op.f("fk_order_item_contract_item_id_contract_item"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "version_id"],
            ["order_version.order_id", "order_version.id"],
            name=op.f("fk_order_item_order_id_order_version"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["customer_order.id"],
            name=op.f("fk_order_item_order_id_customer_order"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["product.id"],
            name=op.f("fk_order_item_product_id_product"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_item")),
        sa.UniqueConstraint("order_id", "id", name=op.f("uq_order_item_order_id_id")),
        sa.UniqueConstraint("order_id", "line_no", name=op.f("uq_order_item_order_id_line_no")),
    )
    op.create_index(
        op.f("ix_order_item_contract_item_id"), "order_item", ["contract_item_id"], unique=False
    )
    op.create_index(op.f("ix_order_item_product_id"), "order_item", ["product_id"], unique=False)
    op.create_index(op.f("ix_order_item_version_id"), "order_item", ["version_id"], unique=False)
    op.create_table(
        "order_delivery_line",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("order_delivery_id", sa.BigInteger(), nullable=False),
        sa.Column("order_item_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_order_delivery_line_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["order_id", "order_delivery_id"],
            ["order_delivery.order_id", "order_delivery.id"],
            name=op.f("fk_order_delivery_line_order_id_order_delivery"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "order_item_id"],
            ["order_item.order_id", "order_item.id"],
            name=op.f("fk_order_delivery_line_order_id_order_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_delivery_line")),
    )
    op.create_index(
        op.f("ix_order_delivery_line_order_delivery_id"),
        "order_delivery_line",
        ["order_delivery_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_delivery_line_order_id"), "order_delivery_line", ["order_id"], unique=False
    )
    op.create_index(
        op.f("ix_order_delivery_line_order_item_id"),
        "order_delivery_line",
        ["order_item_id"],
        unique=False,
    )
    op.create_table(
        "order_payment_node",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("contract_payment_term_id", sa.BigInteger(), nullable=True),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("order_delivery_id", sa.BigInteger(), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("payment_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("percent", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("anchor_event", sa.Text(), nullable=True),
        sa.Column("offset_days", sa.Integer(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("method", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "anchor_event IN ('contract_signed', 'order_issued', 'payment_received', 'shipped', 'arrived', 'delivered', 'installed', 'commissioned', 'accepted')",
            name=op.f("ck_order_payment_node_anchor_event_enum"),
        ),
        sa.CheckConstraint(
            "payment_type IN ('advance', 'pre_shipment', 'on_delivery', 'on_acceptance', 'progress', 'other')",
            name=op.f("ck_order_payment_node_payment_type_enum"),
        ),
        sa.CheckConstraint(
            "source IN ('order', 'contract', 'contract_and_order')",
            name=op.f("ck_order_payment_node_source_enum"),
        ),
        sa.CheckConstraint(
            "(anchor_event IS NULL) = (offset_days IS NULL)",
            name=op.f("ck_order_payment_node_anchor_with_days"),
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_order_payment_node_amount_non_negative")),
        sa.CheckConstraint(
            "percent > 0 AND percent <= 100", name=op.f("ck_order_payment_node_percent_range")
        ),
        sa.ForeignKeyConstraint(
            ["contract_payment_term_id"],
            ["contract_payment_term.id"],
            name=op.f("fk_order_payment_node_contract_payment_term"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "order_delivery_id"],
            ["order_delivery.order_id", "order_delivery.id"],
            name=op.f("fk_order_payment_node_order_id_order_delivery"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "version_id"],
            ["order_version.order_id", "order_version.id"],
            name=op.f("fk_order_payment_node_order_id_order_version"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["customer_order.id"],
            name=op.f("fk_order_payment_node_order_id_customer_order"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_payment_node")),
        sa.UniqueConstraint("order_id", "id", name=op.f("uq_order_payment_node_order_id_id")),
        sa.UniqueConstraint("order_id", "seq", name=op.f("uq_order_payment_node_order_id_seq")),
    )
    op.create_index(
        op.f("ix_order_payment_node_contract_payment_term_id"),
        "order_payment_node",
        ["contract_payment_term_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_payment_node_order_delivery_id"),
        "order_payment_node",
        ["order_delivery_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_payment_node_version_id"), "order_payment_node", ["version_id"], unique=False
    )
    # 批次与付款节点互相引用成环：两张表都建好后再加批次指向起算节点的外键。
    op.create_foreign_key(
        op.f("fk_order_delivery_order_id_order_payment_node"),
        "order_delivery",
        "order_payment_node",
        ["order_id", "anchor_payment_node_id"],
        ["order_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_order_delivery_order_id_order_payment_node"),
        "order_delivery",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_order_payment_node_version_id"), table_name="order_payment_node")
    op.drop_index(op.f("ix_order_payment_node_order_delivery_id"), table_name="order_payment_node")
    op.drop_index(
        op.f("ix_order_payment_node_contract_payment_term_id"), table_name="order_payment_node"
    )
    op.drop_table("order_payment_node")
    op.drop_index(op.f("ix_order_delivery_line_order_item_id"), table_name="order_delivery_line")
    op.drop_index(op.f("ix_order_delivery_line_order_id"), table_name="order_delivery_line")
    op.drop_index(
        op.f("ix_order_delivery_line_order_delivery_id"), table_name="order_delivery_line"
    )
    op.drop_table("order_delivery_line")
    op.drop_index(op.f("ix_order_item_version_id"), table_name="order_item")
    op.drop_index(op.f("ix_order_item_product_id"), table_name="order_item")
    op.drop_index(op.f("ix_order_item_contract_item_id"), table_name="order_item")
    op.drop_table("order_item")
    op.drop_index(op.f("ix_order_delivery_version_id"), table_name="order_delivery")
    op.drop_index(op.f("ix_order_delivery_contract_delivery_id"), table_name="order_delivery")
    op.drop_index(op.f("ix_order_delivery_anchor_payment_node_id"), table_name="order_delivery")
    op.drop_table("order_delivery")
    op.drop_index(op.f("ix_order_change_order_version_id"), table_name="order_change")
    op.drop_table("order_change")
    op.drop_index(op.f("ix_order_version_contract_version_id"), table_name="order_version")
    op.drop_table("order_version")
    op.drop_index(op.f("ix_customer_order_project_id"), table_name="customer_order")
    op.drop_index(op.f("ix_customer_order_currency"), table_name="customer_order")
    op.drop_index(op.f("ix_customer_order_country"), table_name="customer_order")
    op.drop_index(op.f("ix_customer_order_contract_id"), table_name="customer_order")
    op.drop_table("customer_order")
