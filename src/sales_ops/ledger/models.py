"""业务台账的数据库模型：docs/business-model.mmd 中实体的物理实现。

约定（docs/design.md 第 5 节）：
- 表名、字段名 = ER 图实体名、属性名的小写形式；ER 图之外只多出 `created_at`、
  聚合根的版本号 `version` 与复合外键用的冗余列。
- 可空 = 文件没写或尚未发生，不填默认值。
- 删除规则：归属的子表 CASCADE；主数据、跨层引用 RESTRICT；同一份合同（订单）内部的引用
  NO ACTION（同样拒绝删除被引用的行，但在语句结束时才检查，删整份合同时级联删除的先后顺序不影响结果）。
- 不定义 relationship：写入方按层 flush 取得 id，跨行的一致性由约束保证。
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sales_ops.db import Base
from sales_ops.ledger.vocab import (
    AmountMethod,
    AnchorEvent,
    AppliesTo,
    AuditAction,
    AuditPath,
    Awaiting,
    ChangeType,
    DeliveryEventType,
    Incoterm,
    OrderKind,
    PaymentType,
    ProductType,
    Source,
    enum_check,
)

# 外键的删除规则
CASCADE = "CASCADE"
RESTRICT = "RESTRICT"

CODE = CHAR(3)  # ISO 三位字母代码
MONEY = Numeric(18, 2)  # 金额
PRICE = Numeric(18, 6)  # 单价
QUANTITY = Numeric(18, 3)  # 数量
PERCENT = Numeric(7, 4)  # 百分比，30.0000 = 30%


def _id() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _version() -> Mapped[int]:
    """聚合根的版本号：新建为 1，聚合（根与子记录）每改一次加 1（规则 9.4）。由服务层维护。"""
    return mapped_column(Integer, nullable=False, server_default="1")


def _fk(
    target: str,
    ondelete: str,
    *,
    nullable: bool = False,
    index: bool = True,
    name: str | None = None,
) -> Any:
    """单列外键。index=False 只用于已被某个唯一约束的首列覆盖的外键列（最左前缀可用于查找）。

    name 只在按命名约定生成的名字超过 PostgreSQL 的 63 个字符时给出（超长会被截断并加哈希）。
    """
    return mapped_column(
        BigInteger,
        ForeignKey(target, ondelete=ondelete, name=name),
        nullable=nullable,
        index=index,
    )


def _code_fk(target: str) -> Any:
    return mapped_column(CODE, ForeignKey(target, ondelete=RESTRICT), index=True)


def same_document_fk(
    owner: str, column: str, target: str, *, ondelete: str | None = None, use_alter: bool = False
) -> ForeignKeyConstraint:
    """复合外键 (owner, column) → target(owner, id)：被引用的行必须属于同一份合同（订单）。

    column 为空时不检查（MATCH SIMPLE），对应"没有指向"。target 须有 UNIQUE (owner, id)。
    """
    return ForeignKeyConstraint(
        [owner, column],
        [f"{target}.{owner}", f"{target}.id"],
        ondelete=ondelete,
        use_alter=use_alter,
    )


def positive(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} > 0", name=f"{column}_positive")


def non_negative(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} >= 0", name=f"{column}_non_negative")


def percent_range(column: str = "percent") -> CheckConstraint:
    return CheckConstraint(f"{column} > 0 AND {column} <= 100", name=f"{column}_range")


def both_or_neither(a: str, b: str, name: str) -> CheckConstraint:
    return CheckConstraint(f"({a} IS NULL) = ({b} IS NULL)", name=name)


def change_before_after() -> tuple[CheckConstraint, CheckConstraint]:
    """变更记录：新增时没有改前，删除时没有改后（规则 5.1）。"""
    return (
        CheckConstraint("change_type <> 'added' OR before IS NULL", name="added_without_before"),
        CheckConstraint("change_type <> 'removed' OR after IS NULL", name="removed_without_after"),
    )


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
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class Customer(Base):
    __tablename__ = "customer"

    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(Text)
    country: Mapped[str] = _code_fk("country.code")
    tax_id: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (not_blank("model"), enum_check("product_type", ProductType))

    id: Mapped[int] = _id()
    model: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    product_type: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


# ---------- 合同层：合同的当前整合版本（规则 5.1） ----------


class Contract(Base):
    __tablename__ = "contract"
    __table_args__ = (
        UniqueConstraint("customer_id", "contract_no"),
        not_blank("contract_no"),
        non_negative("total_amount"),
        CheckConstraint("valid_until >= valid_from", name="valid_range"),
        enum_check("incoterm", Incoterm),
    )

    id: Mapped[int] = _id()
    project_id: Mapped[int] = _fk("project.id", RESTRICT)
    customer_id: Mapped[int] = _fk("customer.id", RESTRICT, index=False)
    contract_no: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str] = _code_fk("country.code")
    currency: Mapped[str] = _code_fk("currency.code")
    total_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    incoterm: Mapped[str | None] = mapped_column(Text)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ContractVersion(Base):
    __tablename__ = "contract_version"
    __table_args__ = (
        UniqueConstraint("contract_id", "version_no"),
        UniqueConstraint("contract_id", "id"),
        not_blank("doc_no"),
    )

    id: Mapped[int] = _id()
    contract_id: Mapped[int] = _fk("contract.id", CASCADE, index=False)
    version_no: Mapped[int] = mapped_column(Integer)
    doc_no: Mapped[str | None] = mapped_column(Text)
    doc_title: Mapped[str | None] = mapped_column(Text)
    signed_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()


class ContractChange(Base):
    __tablename__ = "contract_change"
    __table_args__ = (enum_check("change_type", ChangeType), *change_before_after())

    id: Mapped[int] = _id()
    contract_version_id: Mapped[int] = _fk("contract_version.id", CASCADE)
    table_name: Mapped[str] = mapped_column(Text)
    row_id: Mapped[int] = mapped_column(BigInteger)
    change_type: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()


class ContractItem(Base):
    __tablename__ = "contract_item"
    __table_args__ = (
        UniqueConstraint("contract_id", "line_no"),
        UniqueConstraint("contract_id", "id"),
        same_document_fk("contract_id", "version_id", "contract_version"),
        positive("quantity"),
        non_negative("unit_price"),
        non_negative("amount"),
    )

    id: Mapped[int] = _id()
    contract_id: Mapped[int] = _fk("contract.id", CASCADE, index=False)
    product_id: Mapped[int] = _fk("product.id", RESTRICT)
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    created_at: Mapped[datetime] = _created_at()


class ContractDelivery(Base):
    __tablename__ = "contract_delivery"
    __table_args__ = (
        UniqueConstraint("contract_id", "batch_no"),
        UniqueConstraint("contract_id", "id"),
        same_document_fk("contract_id", "version_id", "contract_version"),
        # 与付款条款互相引用成环：两张表建好后再加这个外键。
        same_document_fk(
            "contract_id", "anchor_payment_term_id", "contract_payment_term", use_alter=True
        ),
        enum_check("due_anchor", AnchorEvent),
        both_or_neither("due_anchor", "due_offset_days", "due_anchor_with_days"),
        CheckConstraint(
            "(due_anchor IS NOT DISTINCT FROM 'payment_received')"
            " = (anchor_payment_term_id IS NOT NULL)",
            name="payment_anchor_has_term",
        ),
    )

    id: Mapped[int] = _id()
    contract_id: Mapped[int] = _fk("contract.id", CASCADE, index=False)
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    batch_no: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date)
    due_anchor: Mapped[str | None] = mapped_column(Text)
    due_offset_days: Mapped[int | None] = mapped_column(Integer)
    anchor_payment_term_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ContractDeliveryLine(Base):
    """批次内各行数量。contract_id 是冗余列，供两个复合外键保证批次与明细属于同一份合同。"""

    __tablename__ = "contract_delivery_line"
    __table_args__ = (
        same_document_fk(
            "contract_id", "contract_delivery_id", "contract_delivery", ondelete=CASCADE
        ),
        same_document_fk("contract_id", "contract_item_id", "contract_item", ondelete=CASCADE),
        positive("quantity"),
    )

    id: Mapped[int] = _id()
    contract_id: Mapped[int] = mapped_column(BigInteger, index=True)
    contract_delivery_id: Mapped[int] = mapped_column(BigInteger, index=True)
    contract_item_id: Mapped[int] = mapped_column(BigInteger, index=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    created_at: Mapped[datetime] = _created_at()


class ContractPaymentTerm(Base):
    __tablename__ = "contract_payment_term"
    __table_args__ = (
        UniqueConstraint("contract_id", "seq"),
        UniqueConstraint("contract_id", "id"),
        same_document_fk("contract_id", "version_id", "contract_version"),
        same_document_fk("contract_id", "contract_delivery_id", "contract_delivery"),
        enum_check("payment_type", PaymentType),
        enum_check("applies_to", AppliesTo),
        enum_check("amount_method", AmountMethod),
        enum_check("anchor_event", AnchorEvent),
        CheckConstraint(
            "(applies_to = 'one_batch') = (contract_delivery_id IS NOT NULL)",
            name="one_batch_has_delivery",
        ),
        CheckConstraint(
            "amount_method <> 'percent' OR percent IS NOT NULL", name="percent_method_has_percent"
        ),
        CheckConstraint(
            "amount_method <> 'fixed' OR amount IS NOT NULL", name="fixed_method_has_amount"
        ),
        percent_range(),
        non_negative("amount"),
        both_or_neither("anchor_event", "offset_days", "anchor_with_days"),
    )

    id: Mapped[int] = _id()
    contract_id: Mapped[int] = _fk("contract.id", CASCADE, index=False)
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    seq: Mapped[int] = mapped_column(Integer)
    payment_type: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    applies_to: Mapped[str] = mapped_column(Text)
    contract_delivery_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    amount_method: Mapped[str] = mapped_column(Text)
    percent: Mapped[Decimal | None] = mapped_column(PERCENT)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    anchor_event: Mapped[str | None] = mapped_column(Text)
    offset_days: Mapped[int | None] = mapped_column(Integer)
    method: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


# ---------- 订单层：执行标准（规则 3.1-3.3） ----------


class CustomerOrder(Base):
    __tablename__ = "customer_order"
    __table_args__ = (
        UniqueConstraint("customer_id", "order_no"),
        not_blank("order_no"),
        non_negative("total_amount"),
        enum_check("kind", OrderKind),
        enum_check("incoterm", Incoterm),
        # 由合同生成的订单：没有订单号，必须指向合同（规则 4.2）
        CheckConstraint(
            "kind <> 'contract' OR (order_no IS NULL AND contract_id IS NOT NULL)",
            name="contract_kind_fields",
        ),
    )

    id: Mapped[int] = _id()
    project_id: Mapped[int] = _fk("project.id", RESTRICT)
    customer_id: Mapped[int] = _fk("customer.id", RESTRICT, index=False)
    contract_id: Mapped[int | None] = _fk("contract.id", RESTRICT, nullable=True)
    kind: Mapped[str] = mapped_column(Text)
    order_no: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str] = _code_fk("country.code")
    currency: Mapped[str] = _code_fk("currency.code")
    total_amount: Mapped[Decimal] = mapped_column(MONEY)
    incoterm: Mapped[str | None] = mapped_column(Text)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class OrderVersion(Base):
    __tablename__ = "order_version"
    __table_args__ = (
        UniqueConstraint("order_id", "version_no"),
        UniqueConstraint("order_id", "id"),
        not_blank("doc_ref"),
    )

    id: Mapped[int] = _id()
    order_id: Mapped[int] = _fk("customer_order.id", CASCADE, index=False)
    version_no: Mapped[int] = mapped_column(Integer)
    doc_ref: Mapped[str | None] = mapped_column(Text)
    issued_date: Mapped[date | None] = mapped_column(Date)
    contract_version_id: Mapped[int | None] = _fk("contract_version.id", RESTRICT, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class OrderChange(Base):
    __tablename__ = "order_change"
    __table_args__ = (enum_check("change_type", ChangeType), *change_before_after())

    id: Mapped[int] = _id()
    order_version_id: Mapped[int] = _fk("order_version.id", CASCADE)
    table_name: Mapped[str] = mapped_column(Text)
    row_id: Mapped[int] = mapped_column(BigInteger)
    change_type: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()


class OrderItem(Base):
    __tablename__ = "order_item"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no"),
        UniqueConstraint("order_id", "id"),
        same_document_fk("order_id", "version_id", "order_version"),
        positive("quantity"),
        non_negative("unit_price"),
        non_negative("amount"),
        enum_check("source", Source),
    )

    id: Mapped[int] = _id()
    order_id: Mapped[int] = _fk("customer_order.id", CASCADE, index=False)
    product_id: Mapped[int] = _fk("product.id", RESTRICT)
    contract_item_id: Mapped[int | None] = _fk("contract_item.id", RESTRICT, nullable=True)
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal] = mapped_column(PRICE)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class OrderDelivery(Base):
    __tablename__ = "order_delivery"
    __table_args__ = (
        UniqueConstraint("order_id", "batch_no"),
        UniqueConstraint("order_id", "id"),
        same_document_fk("order_id", "version_id", "order_version"),
        # 与付款节点互相引用成环：两张表建好后再加这个外键。
        same_document_fk(
            "order_id", "anchor_payment_node_id", "order_payment_node", use_alter=True
        ),
        enum_check("due_anchor", AnchorEvent),
        both_or_neither("due_anchor", "due_offset_days", "due_anchor_with_days"),
        CheckConstraint(
            "(due_anchor IS NOT DISTINCT FROM 'payment_received')"
            " = (anchor_payment_node_id IS NOT NULL)",
            name="payment_anchor_has_node",
        ),
        enum_check("source", Source),
    )

    id: Mapped[int] = _id()
    order_id: Mapped[int] = _fk("customer_order.id", CASCADE, index=False)
    contract_delivery_id: Mapped[int | None] = _fk("contract_delivery.id", RESTRICT, nullable=True)
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    batch_no: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date)
    due_anchor: Mapped[str | None] = mapped_column(Text)
    due_offset_days: Mapped[int | None] = mapped_column(Integer)
    anchor_payment_node_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class OrderDeliveryLine(Base):
    """批次内各行数量。order_id 是冗余列，供两个复合外键保证批次与明细属于同一张订单。"""

    __tablename__ = "order_delivery_line"
    __table_args__ = (
        same_document_fk("order_id", "order_delivery_id", "order_delivery", ondelete=CASCADE),
        same_document_fk("order_id", "order_item_id", "order_item", ondelete=CASCADE),
        positive("quantity"),
    )

    id: Mapped[int] = _id()
    order_id: Mapped[int] = mapped_column(BigInteger, index=True)
    order_delivery_id: Mapped[int] = mapped_column(BigInteger, index=True)
    order_item_id: Mapped[int] = mapped_column(BigInteger, index=True)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    created_at: Mapped[datetime] = _created_at()


class OrderPaymentNode(Base):
    """具体到批次与金额的应收款项（规则 7.4）。"""

    __tablename__ = "order_payment_node"
    __table_args__ = (
        UniqueConstraint("order_id", "seq"),
        UniqueConstraint("order_id", "id"),
        same_document_fk("order_id", "version_id", "order_version"),
        same_document_fk("order_id", "order_delivery_id", "order_delivery"),
        enum_check("payment_type", PaymentType),
        enum_check("anchor_event", AnchorEvent),
        enum_check("source", Source),
        percent_range(),
        non_negative("amount"),
        both_or_neither("anchor_event", "offset_days", "anchor_with_days"),
    )

    id: Mapped[int] = _id()
    order_id: Mapped[int] = _fk("customer_order.id", CASCADE, index=False)
    contract_payment_term_id: Mapped[int | None] = _fk(
        "contract_payment_term.id",
        RESTRICT,
        nullable=True,
        name="fk_order_payment_node_contract_payment_term",
    )
    version_id: Mapped[int] = mapped_column(BigInteger, index=True)
    order_delivery_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    seq: Mapped[int] = mapped_column(Integer)
    payment_type: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    percent: Mapped[Decimal | None] = mapped_column(PERCENT)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    anchor_event: Mapped[str | None] = mapped_column(Text)
    offset_days: Mapped[int | None] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date)
    method: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


# ---------- 事实：生产（规则 8.4） ----------
# 事实表指向订单层与主数据的外键 RESTRICT：已有事实的订单行不能删除（规则 4.5）。


class ProductionOrder(Base):
    """我方下给生产部门的生产订单；项目内统一排产，不跨项目（规则 2.4）。"""

    __tablename__ = "production_order"
    __table_args__ = (
        not_blank("production_no"),
        CheckConstraint("completed_on >= issued_on", name="completed_after_issued"),
    )

    id: Mapped[int] = _id()
    project_id: Mapped[int] = _fk("project.id", RESTRICT)
    production_no: Mapped[str] = mapped_column(Text, unique=True)
    issued_on: Mapped[date] = mapped_column(Date)
    required_by: Mapped[date | None] = mapped_column(Date)
    completed_on: Mapped[date | None] = mapped_column(Date)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class ProductionLine(Base):
    """按产品聚合项目内各订单的需求；有特殊要求的单独成行。"""

    __tablename__ = "production_line"
    __table_args__ = (positive("quantity"),)

    id: Mapped[int] = _id()
    production_order_id: Mapped[int] = _fk("production_order.id", CASCADE)
    product_id: Mapped[int] = _fk("product.id", RESTRICT)
    spec_note: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    created_at: Mapped[datetime] = _created_at()


class ProductionAllocation(Base):
    """生产明细分配到订单的批次明细；同一对只分配一次。"""

    __tablename__ = "production_allocation"
    __table_args__ = (
        UniqueConstraint(
            "production_line_id",
            "order_delivery_line_id",
            name="uq_production_allocation_line_pair",
        ),
        positive("quantity"),
    )

    id: Mapped[int] = _id()
    production_line_id: Mapped[int] = _fk("production_line.id", CASCADE, index=False)
    order_delivery_line_id: Mapped[int] = _fk(
        "order_delivery_line.id", RESTRICT, name="fk_production_allocation_order_delivery_line"
    )
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    created_at: Mapped[datetime] = _created_at()


# ---------- 事实：出运与交付（规则 8.2、8.5-8.10） ----------


class Shipment(Base):
    """一次出运：销售运营的要求，物流回填的预计与实际；合并的各批共用运输节点（规则 8.10）。"""

    __tablename__ = "shipment"
    __table_args__ = (
        not_blank("shipment_no"),
        CheckConstraint("arrived_on >= shipped_on", name="arrived_after_shipped"),
    )

    id: Mapped[int] = _id()
    project_id: Mapped[int] = _fk("project.id", RESTRICT)
    shipment_no: Mapped[str] = mapped_column(Text, unique=True)
    requested_on: Mapped[date | None] = mapped_column(Date)
    etd: Mapped[date | None] = mapped_column(Date)
    eta: Mapped[date | None] = mapped_column(Date)
    bl_no: Mapped[str | None] = mapped_column(Text)
    shipped_on: Mapped[date | None] = mapped_column(Date)
    arrived_on: Mapped[date | None] = mapped_column(Date)
    customs_cleared_on: Mapped[date | None] = mapped_column(Date)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class ShipmentBatch(Base):
    """出运中的一批；一批只在一次出运中（唯一）。D 组术语下各批分别记送达。"""

    __tablename__ = "shipment_batch"

    id: Mapped[int] = _id()
    shipment_id: Mapped[int] = _fk("shipment.id", CASCADE)
    order_delivery_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("order_delivery.id", ondelete=RESTRICT), unique=True
    )
    required_delivery_date: Mapped[date | None] = mapped_column(Date)
    est_delivered_on: Mapped[date | None] = mapped_column(Date)
    delivered_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()


class DeliveryEvent(Base):
    """按批次记录的安装完成、上线投运、验收；每批每种最多一次。"""

    __tablename__ = "delivery_event"
    __table_args__ = (
        UniqueConstraint("order_delivery_id", "event_type"),
        enum_check("event_type", DeliveryEventType),
    )

    id: Mapped[int] = _id()
    order_delivery_id: Mapped[int] = _fk("order_delivery.id", RESTRICT, index=False)
    event_type: Mapped[str] = mapped_column(Text)
    occurred_on: Mapped[date] = mapped_column(Date)
    ref_no: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


# ---------- 事实：收款（规则 7.8、7.9） ----------


class PaymentRequest(Base):
    """请款：一个节点可以请款多次。请款不作为起算事件（规则 7.11）。"""

    __tablename__ = "payment_request"

    id: Mapped[int] = _id()
    order_payment_node_id: Mapped[int] = _fk("order_payment_node.id", RESTRICT)
    requested_on: Mapped[date] = mapped_column(Date)
    invoice_no: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class PaymentReceipt(Base):
    """到账：一笔只来自一个客户，到多少记多少。"""

    __tablename__ = "payment_receipt"
    __table_args__ = (positive("amount"),)

    id: Mapped[int] = _id()
    customer_id: Mapped[int] = _fk("customer.id", RESTRICT)
    received_on: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = _code_fk("currency.code")
    amount: Mapped[Decimal] = mapped_column(MONEY)
    bank_ref: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = _version()
    created_at: Mapped[datetime] = _created_at()


class ReceiptAllocation(Base):
    """到账分给付款节点；节点累计分到的金额达到应收金额即为收齐。同一对只分配一次。"""

    __tablename__ = "receipt_allocation"
    __table_args__ = (
        UniqueConstraint("receipt_id", "order_payment_node_id"),
        positive("amount"),
    )

    id: Mapped[int] = _id()
    receipt_id: Mapped[int] = _fk("payment_receipt.id", CASCADE, index=False)
    order_payment_node_id: Mapped[int] = _fk("order_payment_node.id", RESTRICT)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    created_at: Mapped[datetime] = _created_at()


# ---------- 审计（规则 9.5） ----------
# 只由 ledger/audit.py 插入，代码中没有修改与删除。ER 图不画：不是业务实体。


class AuditOperation(Base):
    """一次写入（一个事务）。created_at 是事务开始的时刻。"""

    __tablename__ = "audit_operation"
    __table_args__ = (enum_check("path", AuditPath),)

    id: Mapped[int] = _id()
    path: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class AuditChange(Base):
    """一次写入中一条记录的变化；改前、改后是整行。

    table_name 与 row_id 不是外键：记录可能已经删除，历史仍要查得到。
    """

    __tablename__ = "audit_change"
    __table_args__ = (
        enum_check("action", AuditAction),
        CheckConstraint("(action = 'create') = (before IS NULL)", name="create_without_before"),
        CheckConstraint("(action = 'delete') = (after IS NULL)", name="delete_without_after"),
        Index(None, "table_name", "row_id"),
    )

    id: Mapped[int] = _id()
    operation_id: Mapped[int] = _fk("audit_operation.id", RESTRICT)
    table_name: Mapped[str] = mapped_column(Text)
    row_id: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(Text)
    # none_as_null：没有改前（改后）时存 SQL 的 NULL，不是 JSON 的 null
    before: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = _created_at()
