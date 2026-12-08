"""业务数据的数据库模型：docs/business-model.mmd 中实体的物理实现。

约定（提案 docs/changes/v1.2.md "通用约定"）：
- 表名、字段名 = ER 图实体名、属性名的小写形式；ER 图之外只多出 `created_at` 与复合外键用的冗余列。
- 可空 = 文件没写或尚未发生，不填默认值。
- 删除规则：归属的子表 CASCADE；主数据、跨层引用 RESTRICT；同一份合同（订单）内部的引用
  NO ACTION（同样拒绝删除被引用的行，但在语句结束时才检查，删整份合同时级联删除的先后顺序不影响结果）。
- 不定义 relationship：写入方按层 flush 取得 id，跨行的一致性由约束保证。
"""

from datetime import datetime

from sqlalchemy import CHAR, BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from sales_ops.business.vocab import Awaiting, ProductType, enum_check
from sales_ops.db import Base

# 外键的删除规则
CASCADE = "CASCADE"
RESTRICT = "RESTRICT"

CODE = CHAR(3)  # ISO 三位字母代码


def _id() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def not_blank(column: str) -> CheckConstraint:
    """编号非空白：NOT NULL 拦不住空字符串与纯空格。列为空时通过。"""
    return CheckConstraint(f"btrim({column}) <> ''", name=f"{column}_not_blank")


# ---------- 代码表 ----------


class Country(Base):
    """ISO 3166-1 国家；数据由迁移写入（migrations/data/iso3166_countries.csv）。"""

    __tablename__ = "country"

    code: Mapped[str] = mapped_column(CODE, primary_key=True)
    name_zh: Mapped[str] = mapped_column(Text)
    name_en: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Currency(Base):
    """ISO 4217 币种；数据由迁移写入（migrations/data/iso4217_currencies.csv）。"""

    __tablename__ = "currency"

    code: Mapped[str] = mapped_column(CODE, primary_key=True)
    name_zh: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


# ---------- 主数据 ----------


class Project(Base):
    __tablename__ = "project"
    __table_args__ = (not_blank("code"), enum_check("awaiting", Awaiting))

    id: Mapped[int] = _id()
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    awaiting: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Customer(Base):
    __tablename__ = "customer"

    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(Text)
    country: Mapped[str] = mapped_column(
        CODE, ForeignKey("country.code", ondelete=RESTRICT), index=True
    )
    tax_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (not_blank("model"), enum_check("product_type", ProductType))

    id: Mapped[int] = _id()
    model: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    product_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
