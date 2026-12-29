"""业务台账服务层的输入输出模型（Pydantic）。HTTP 接口与以后的 Agent 工具都用这些模型。

约定（docs/archive/changes/v1.3.md "接口模型"）：
- 字段名、类型与精度与数据库一致；金额、单价、数量用 Decimal，JSON 中输出为字符串。
- 写入模型 `extra="forbid"`：未知字段是错误，不静默忽略。
- 修改模型（XxxUpdate）按 JSON Merge Patch：没传的字段不变，传 null 的清空。
  非空列写成 `字段: 类型 = None`：可以不传，传 null 时校验失败（默认值不参与校验）。
  归属字段不出现在修改模型中，传了就抛 ownership_immutable（规则 9.3，见 FactUpdate）。
  子记录列表传了就整体替换：列表里每一项都是完整的一行，没写的可空字段为空。
- 输出模型不含 `created_at` 与复合外键的冗余列。
- 可以据此修改的记录（聚合根）输出都带 `version`，嵌套在别处时也带；只作引用的（XxxRef、
  NodeAllocationOut）不带。
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sales_ops.ledger.errors import violation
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
)

# ISO 三位字母代码（国家 ISO 3166-1，币种 ISO 4217）
Code3 = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
# 必填的文本：去掉首尾空白后不能为空
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# 登记的金额：大于 0，位数与数据库 NUMERIC(18, 2) 一致（多出的小数位是错误，不四舍五入）
Money = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
# 登记的数量：大于 0，位数与 NUMERIC(18, 3) 一致
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)]


class InModel(BaseModel):
    # use_enum_values：枚举存为取值字符串，与数据库的 TEXT + CHECK 一致。
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class FactUpdate(InModel):
    """事实的修改模型。归属挂错了，删除后重新登记，不能改（规则 9.3）。

    传了归属字段就抛 RuleViolation，不是"未知字段"的校验错误：调用方由此知道该怎么更正。
    Pydantic 只收集 ValueError 与 AssertionError，其他异常原样抛出，所以各调用方都能按业务错误处理。
    """

    OWNERSHIP: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="before")
    @classmethod
    def _reject_ownership(cls, data: Any) -> Any:
        for field in cls.OWNERSHIP:
            if isinstance(data, dict) and field in data:
                raise violation(
                    "ownership_immutable", f"{field} 登记后不能修改；挂错了请删除后重新登记"
                )
        return data


class OutModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """列表：本页的行与符合条件的总行数。"""

    items: list[T]
    total: int


# ---------- 代码表 ----------


class CountryOut(OutModel):
    code: str
    name_zh: str
    name_en: str


class CurrencyOut(OutModel):
    code: str
    name_zh: str


# ---------- 主数据 ----------


class ProjectCreate(InModel):
    code: Text
    name: Text
    awaiting: Awaiting | None = None


class ProjectUpdate(InModel):
    code: Text = None
    name: Text = None
    awaiting: Awaiting | None = None


class ProjectOut(OutModel):
    id: int
    version: int
    code: str
    name: str
    awaiting: Awaiting | None


class CustomerCreate(InModel):
    name: Text
    country: Code3
    tax_id: str | None = None


class CustomerUpdate(InModel):
    name: Text = None
    country: Code3 = None
    tax_id: str | None = None


class CustomerOut(OutModel):
    id: int
    version: int
    name: str
    country: str
    tax_id: str | None


class ProductCreate(InModel):
    model: Text
    name: Text
    product_type: ProductType


class ProductUpdate(InModel):
    model: Text = None
    name: Text = None
    product_type: ProductType = None


class ProductOut(OutModel):
    id: int
    version: int
    model: str
    name: str
    product_type: ProductType


# ---------- 事实：到账 ----------


class ReceiptAllocationIn(InModel):
    order_payment_node_id: int
    amount: Money


class ReceiptCreate(InModel):
    customer_id: int
    received_on: date
    currency: Code3
    amount: Money
    bank_ref: str | None = None
    allocations: list[ReceiptAllocationIn] = Field(
        description="分给哪些付款节点；分配之和等于到账金额"
    )


class ReceiptUpdate(FactUpdate):
    OWNERSHIP = ("customer_id",)

    received_on: date = None
    currency: Code3 = None
    amount: Money = None
    bank_ref: str | None = None
    allocations: list[ReceiptAllocationIn] = Field(None, description="传了就整体替换")


class ReceiptAllocationOut(OutModel):
    id: int
    order_payment_node_id: int
    amount: Decimal


class ReceiptDetail(OutModel):
    id: int
    version: int
    customer_id: int
    received_on: date
    currency: str
    amount: Decimal
    bank_ref: str | None
    allocations: list[ReceiptAllocationOut]


# ---------- 事实：请款 ----------


class PaymentRequestCreate(InModel):
    order_payment_node_id: int
    requested_on: date
    invoice_no: str | None = None


class PaymentRequestUpdate(FactUpdate):
    OWNERSHIP = ("order_payment_node_id",)

    requested_on: date = None
    invoice_no: str | None = None


class PaymentRequestOut(OutModel):
    id: int
    version: int
    order_payment_node_id: int
    requested_on: date
    invoice_no: str | None


# ---------- 事实：交付事件 ----------


class DeliveryEventCreate(InModel):
    order_delivery_id: int
    event_type: DeliveryEventType
    occurred_on: date
    ref_no: str | None = None
    note: str | None = None


class DeliveryEventUpdate(FactUpdate):
    OWNERSHIP = ("order_delivery_id", "event_type")

    occurred_on: date = None
    ref_no: str | None = None
    note: str | None = None


class DeliveryEventOut(OutModel):
    id: int
    version: int
    order_delivery_id: int
    event_type: DeliveryEventType
    occurred_on: date
    ref_no: str | None
    note: str | None


# ---------- 事实：出运 ----------


class ShipmentBatchIn(InModel):
    order_delivery_id: int
    required_delivery_date: date | None = None
    est_delivered_on: date | None = Field(None, description="预计送达日，仅 D 组术语")
    delivered_on: date | None = Field(None, description="实际送达日，仅 D 组术语")


class ShipmentCreate(InModel):
    project_id: int
    shipment_no: Text
    requested_on: date | None = None
    etd: date | None = None
    eta: date | None = None
    bl_no: str | None = None
    shipped_on: date | None = None
    arrived_on: date | None = None
    customs_cleared_on: date | None = Field(None, description="清关日，仅出运含 DDP 批次时")
    batches: list[ShipmentBatchIn]


class ShipmentUpdate(FactUpdate):
    OWNERSHIP = ("project_id",)

    shipment_no: Text = None
    requested_on: date | None = None
    etd: date | None = None
    eta: date | None = None
    bl_no: str | None = None
    shipped_on: date | None = None
    arrived_on: date | None = None
    customs_cleared_on: date | None = Field(None, description="清关日，仅出运含 DDP 批次时")
    batches: list[ShipmentBatchIn] = Field(
        None, description="传了就整体替换：要列出全部批次，每批写全字段，没写的字段清空"
    )


# ---------- 事实：生产订单 ----------


class ProductionAllocationIn(InModel):
    order_delivery_line_id: int
    quantity: Quantity


class ProductionLineCreate(InModel):
    product_id: int
    spec_note: str | None = None
    quantity: Quantity
    allocations: list[ProductionAllocationIn] = Field(
        description="分给哪些订单批次明细；分配之和等于这一行的数量"
    )


class ProductionLineUpdate(ProductionLineCreate):
    id: int | None = Field(None, description="已有明细的 id；新增的行不写")


class ProductionOrderCreate(InModel):
    project_id: int
    production_no: Text
    issued_on: date
    required_by: date | None = None
    completed_on: date | None = None
    lines: list[ProductionLineCreate]


class ProductionOrderUpdate(FactUpdate):
    OWNERSHIP = ("project_id",)

    production_no: Text = None
    issued_on: date = None
    required_by: date | None = None
    completed_on: date | None = None
    lines: list[ProductionLineUpdate] = Field(
        None, description="传了就整体替换：要列出全部明细，已有的行带 id，每行写全字段与分配"
    )


# ---------- 读模型：合同详情、订单详情、项目全貌 ----------
# 子记录嵌套在所属的对象下，不重复；嵌套行不再列出指向父行的外键。


class CustomerRef(OutModel):
    id: int
    name: str


class ChangeOut(OutModel):
    """变更记录：一份文件改了哪张表的哪一行，改前、改后（规则 5.1）。"""

    id: int
    table_name: str
    row_id: int
    change_type: ChangeType
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class ContractVersionOut(OutModel):
    id: int
    version_no: int
    doc_no: str | None
    doc_title: str | None
    signed_date: date | None
    changes: list[ChangeOut]


class ContractItemOut(OutModel):
    id: int
    product_id: int
    version_id: int
    line_no: int
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class ContractDeliveryLineOut(OutModel):
    id: int
    contract_item_id: int
    quantity: Decimal


class ContractDeliveryOut(OutModel):
    id: int
    version_id: int
    batch_no: int
    due_date: date | None
    due_anchor: AnchorEvent | None
    due_offset_days: int | None
    anchor_payment_term_id: int | None
    delivery_place: str | None
    lines: list[ContractDeliveryLineOut]


class ContractPaymentTermOut(OutModel):
    id: int
    version_id: int
    seq: int
    payment_type: PaymentType
    name: str | None
    applies_to: AppliesTo
    contract_delivery_id: int | None
    amount_method: AmountMethod
    percent: Decimal | None
    amount: Decimal | None
    anchor_event: AnchorEvent | None
    offset_days: int | None
    method: str | None


class ContractDetail(OutModel):
    id: int
    project_id: int
    customer: CustomerRef
    contract_no: str | None
    country: str
    currency: str
    total_amount: Decimal | None
    valid_from: date | None
    valid_until: date | None
    incoterm: Incoterm | None
    delivery_place: str | None
    items: list[ContractItemOut]
    deliveries: list[ContractDeliveryOut]
    payment_terms: list[ContractPaymentTermOut]
    versions: list[ContractVersionOut]


class OrderVersionOut(OutModel):
    id: int
    version_no: int
    doc_ref: str | None
    issued_date: date | None
    contract_version_id: int | None
    changes: list[ChangeOut]


class OrderItemOut(OutModel):
    id: int
    product_id: int
    contract_item_id: int | None
    version_id: int
    line_no: int
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    source: Source


class OrderDeliveryLineOut(OutModel):
    id: int
    order_item_id: int
    quantity: Decimal


class ShipmentRef(OutModel):
    id: int
    shipment_no: str


class BatchDeliveryEventOut(OutModel):
    id: int
    version: int
    event_type: DeliveryEventType
    occurred_on: date
    ref_no: str | None
    note: str | None


class OrderDeliveryOut(OutModel):
    id: int
    contract_delivery_id: int | None
    version_id: int
    batch_no: int
    due_date: date | None
    due_anchor: AnchorEvent | None
    due_offset_days: int | None
    anchor_payment_node_id: int | None
    delivery_place: str | None
    source: Source
    lines: list[OrderDeliveryLineOut]
    shipment: ShipmentRef | None  # 这一批所在的出运；还没出运时为空
    delivery_events: list[BatchDeliveryEventOut]


class NodePaymentRequestOut(OutModel):
    id: int
    version: int
    requested_on: date
    invoice_no: str | None


class NodeAllocationOut(OutModel):
    """一笔到账分给这个节点的金额。"""

    receipt_id: int
    received_on: date
    amount: Decimal


class OrderPaymentNodeOut(OutModel):
    id: int
    contract_payment_term_id: int | None
    version_id: int
    order_delivery_id: int | None
    seq: int
    payment_type: PaymentType
    name: str | None
    percent: Decimal | None
    amount: Decimal
    anchor_event: AnchorEvent | None
    offset_days: int | None
    due_date: date | None
    method: str | None
    source: Source
    payment_requests: list[NodePaymentRequestOut]
    allocations: list[NodeAllocationOut]
    receivable: Decimal  # 应收 = amount
    received: Decimal  # 已收 = 各到账分给这个节点的金额之和
    outstanding: Decimal  # 未收 = 应收 - 已收


class OrderDetail(OutModel):
    id: int
    project_id: int
    customer: CustomerRef
    contract_id: int | None
    kind: OrderKind
    order_no: str | None
    country: str
    currency: str
    total_amount: Decimal
    incoterm: Incoterm | None
    delivery_place: str | None
    items: list[OrderItemOut]
    deliveries: list[OrderDeliveryOut]
    payment_nodes: list[OrderPaymentNodeOut]
    versions: list[OrderVersionOut]


class ProductionAllocationOut(OutModel):
    id: int
    order_delivery_line_id: int
    quantity: Decimal


class ProductionLineOut(OutModel):
    id: int
    product_id: int
    spec_note: str | None
    quantity: Decimal
    allocations: list[ProductionAllocationOut]


class ProductionOrderDetail(OutModel):
    id: int
    version: int
    project_id: int
    production_no: str
    issued_on: date
    required_by: date | None
    completed_on: date | None
    lines: list[ProductionLineOut]


class ShipmentBatchOut(OutModel):
    id: int
    order_delivery_id: int
    required_delivery_date: date | None
    est_delivered_on: date | None
    delivered_on: date | None


class ShipmentDetail(OutModel):
    id: int
    version: int
    project_id: int
    shipment_no: str
    requested_on: date | None
    etd: date | None
    eta: date | None
    bl_no: str | None
    shipped_on: date | None
    arrived_on: date | None
    customs_cleared_on: date | None
    batches: list[ShipmentBatchOut]


class ProjectDetail(ProjectOut):
    """项目全貌：合同、订单与事实。不含状态判断（逾期、按时交付属于第 5 阶段）。"""

    contracts: list[ContractDetail]
    orders: list[OrderDetail]
    production_orders: list[ProductionOrderDetail]
    shipments: list[ShipmentDetail]


# ---------- 审计 ----------


class FieldChangeOut(OutModel):
    before: Any
    after: Any


class AuditChangeOut(OutModel):
    """一条记录的变化。before、after 是整行，按当时的表结构。"""

    table_name: str
    row_id: int
    action: AuditAction
    changed: dict[str, FieldChangeOut] | None = Field(
        description="修改时：改了哪些字段；新建、删除时为空"
    )
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class AuditOperationOut(OutModel):
    """一次写入，与它改动的全部记录。"""

    id: int
    recorded_at: datetime = Field(description="写入的时刻（业务时区）")
    path: AuditPath
    reason: str | None
    changes: list[AuditChangeOut]
