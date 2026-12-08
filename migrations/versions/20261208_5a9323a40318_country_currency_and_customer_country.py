"""country and currency code tables; customer country and tax_id

Revision ID: 5a9323a40318
Revises: be4f2bce3a48
Create Date: 2026-12-08 04:45:49.082320+00:00

代码表数据来自 migrations/data/ 中的 CSV（由 scripts/gen_iso_codes.py 生成）。
customer.country 非空：先加可空列，检查已有行，再改为非空。已有客户行时迁移停下、整体回滚，
并列出这些行；删除这些行后再升级。
"""

import csv
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "5a9323a40318"
down_revision: str | Sequence[str] | None = "be4f2bce3a48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATA = Path(__file__).resolve().parents[1] / "data"


def _read_csv(name: str) -> list[dict[str, str]]:
    with (DATA / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def upgrade() -> None:
    country = op.create_table(
        "country",
        sa.Column("code", sa.CHAR(length=3), nullable=False),
        sa.Column("name_zh", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_country")),
    )
    currency = op.create_table(
        "currency",
        sa.Column("code", sa.CHAR(length=3), nullable=False),
        sa.Column("name_zh", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_currency")),
    )
    op.bulk_insert(country, _read_csv("iso3166_countries.csv"))
    op.bulk_insert(currency, _read_csv("iso4217_currencies.csv"))

    # 1. 加可空列
    op.add_column("customer", sa.Column("country", sa.CHAR(length=3), nullable=True))
    op.add_column("customer", sa.Column("tax_id", sa.Text(), nullable=True))
    # 2. 检查已有行：有国家为空的客户时停下，整个迁移回滚
    missing = (
        op.get_bind()
        .execute(sa.text("SELECT id, name FROM customer WHERE country IS NULL ORDER BY id"))
        .all()
    )
    if missing:
        rows = "\n".join(f"  id={r.id} name={r.name}" for r in missing)
        raise RuntimeError(
            f"customer 表有 {len(missing)} 行没有国家，无法把 country 改为非空：\n{rows}\n"
            "迁移已整体回滚。删除这些行后再升级；需要保留的客户，升级后重新录入并填写国家。"
        )
    # 3. 改为非空
    op.alter_column("customer", "country", existing_type=sa.CHAR(length=3), nullable=False)
    op.create_index(op.f("ix_customer_country"), "customer", ["country"], unique=False)
    op.create_foreign_key(
        op.f("fk_customer_country_country"),
        "customer",
        "country",
        ["country"],
        ["code"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_customer_country_country"), "customer", type_="foreignkey")
    op.drop_index(op.f("ix_customer_country"), table_name="customer")
    op.drop_column("customer", "tax_id")
    op.drop_column("customer", "country")
    op.drop_table("currency")
    op.drop_table("country")
