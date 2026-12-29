"""aggregate version：8 个聚合根加版本号；已有记录取 1

Revision ID: c1267a7ba199
Revises: d7326e0b7559
Create Date: 2026-12-29 06:23:06.595071+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1267a7ba199"
down_revision: str | Sequence[str] | None = "d7326e0b7559"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "customer", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(
        "delivery_event", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(
        "payment_receipt", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(
        "payment_request", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column("product", sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    op.add_column(
        "production_order", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column("project", sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    op.add_column(
        "shipment", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("shipment", "version")
    op.drop_column("project", "version")
    op.drop_column("production_order", "version")
    op.drop_column("product", "version")
    op.drop_column("payment_request", "version")
    op.drop_column("payment_receipt", "version")
    op.drop_column("delivery_event", "version")
    op.drop_column("customer", "version")
