"""shipment and delivery

Revision ID: da16ca939df5
Revises: d9f1bf1e7a0f
Create Date: 2026-12-09 05:09:47.314082+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "da16ca939df5"
down_revision: str | Sequence[str] | None = "d9f1bf1e7a0f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shipment",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_no", sa.Text(), nullable=False),
        sa.Column("requested_on", sa.Date(), nullable=True),
        sa.Column("etd", sa.Date(), nullable=True),
        sa.Column("eta", sa.Date(), nullable=True),
        sa.Column("bl_no", sa.Text(), nullable=True),
        sa.Column("shipped_on", sa.Date(), nullable=True),
        sa.Column("arrived_on", sa.Date(), nullable=True),
        sa.Column("customs_cleared_on", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(shipment_no) <> ''", name=op.f("ck_shipment_shipment_no_not_blank")
        ),
        sa.CheckConstraint(
            "arrived_on >= shipped_on", name=op.f("ck_shipment_arrived_after_shipped")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_shipment_project_id_project"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment")),
        sa.UniqueConstraint("shipment_no", name=op.f("uq_shipment_shipment_no")),
    )
    op.create_index(op.f("ix_shipment_project_id"), "shipment", ["project_id"], unique=False)
    op.create_table(
        "delivery_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("order_delivery_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("ref_no", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('installed', 'commissioned', 'accepted')",
            name=op.f("ck_delivery_event_event_type_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["order_delivery_id"],
            ["order_delivery.id"],
            name=op.f("fk_delivery_event_order_delivery_id_order_delivery"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_delivery_event")),
        sa.UniqueConstraint(
            "order_delivery_id",
            "event_type",
            name=op.f("uq_delivery_event_order_delivery_id_event_type"),
        ),
    )
    op.create_table(
        "shipment_batch",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("order_delivery_id", sa.BigInteger(), nullable=False),
        sa.Column("required_delivery_date", sa.Date(), nullable=True),
        sa.Column("est_delivered_on", sa.Date(), nullable=True),
        sa.Column("delivered_on", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["order_delivery_id"],
            ["order_delivery.id"],
            name=op.f("fk_shipment_batch_order_delivery_id_order_delivery"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipment.id"],
            name=op.f("fk_shipment_batch_shipment_id_shipment"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_batch")),
        sa.UniqueConstraint("order_delivery_id", name=op.f("uq_shipment_batch_order_delivery_id")),
    )
    op.create_index(
        op.f("ix_shipment_batch_shipment_id"), "shipment_batch", ["shipment_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_shipment_batch_shipment_id"), table_name="shipment_batch")
    op.drop_table("shipment_batch")
    op.drop_table("delivery_event")
    op.drop_index(op.f("ix_shipment_project_id"), table_name="shipment")
    op.drop_table("shipment")
