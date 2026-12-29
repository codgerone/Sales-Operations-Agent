"""业务枚举：每个枚举一个 StrEnum，取值的含义见 docs/business-model.mmd 与 docs/business-rules.md。

数据库列为 TEXT，CHECK 约束由 `enum_check` 从这里的取值生成，代码与数据库共用同一份清单。
增删取值要写迁移，改对应的 CHECK 约束。
"""

from enum import StrEnum

from sqlalchemy import CheckConstraint


class Incoterm(StrEnum):
    """贸易术语：Incoterms 2020 的 11 个值（规则 8.8）。"""

    EXW = "EXW"
    FCA = "FCA"
    FAS = "FAS"
    FOB = "FOB"
    CFR = "CFR"
    CIF = "CIF"
    CPT = "CPT"
    CIP = "CIP"
    DAP = "DAP"
    DPU = "DPU"
    DDP = "DDP"


# D 组术语：在指定目的地交付，按批记录送达日（规则 8.8）
D_GROUP = frozenset({Incoterm.DAP, Incoterm.DPU, Incoterm.DDP})


class ProductType(StrEnum):
    """产品类型（规则 8.1）。"""

    GOODS = "goods"
    SOFTWARE = "software"
    SERVICE = "service"
    ENGINEERING = "engineering"


class PaymentType(StrEnum):
    """款项类型（规则 7.1、7.2）。"""

    ADVANCE = "advance"
    PRE_SHIPMENT = "pre_shipment"
    ON_DELIVERY = "on_delivery"
    ON_ACCEPTANCE = "on_acceptance"
    PROGRESS = "progress"
    OTHER = "other"


class AppliesTo(StrEnum):
    """合同付款条款的适用范围（规则 7.4）。"""

    EACH_ORDER = "each_order"
    EACH_BATCH = "each_batch"
    ONE_BATCH = "one_batch"


class AmountMethod(StrEnum):
    """付款金额的确定方式（规则 7.5）。"""

    PERCENT = "percent"
    FIXED = "fixed"
    BALANCE = "balance"


class AnchorEvent(StrEnum):
    """交期与付款的起算事件（规则 7.11）。"""

    CONTRACT_SIGNED = "contract_signed"
    ORDER_ISSUED = "order_issued"
    PAYMENT_RECEIVED = "payment_received"
    SHIPPED = "shipped"
    ARRIVED = "arrived"
    DELIVERED = "delivered"
    INSTALLED = "installed"
    COMMISSIONED = "commissioned"
    ACCEPTED = "accepted"


class Source(StrEnum):
    """订单层每一行的来源（规则 3.3）。"""

    ORDER = "order"
    CONTRACT = "contract"
    CONTRACT_AND_ORDER = "contract_and_order"


class OrderKind(StrEnum):
    """订单种类：客户下达，或由合同生成（规则 4.2）。"""

    CUSTOMER = "customer"
    CONTRACT = "contract"


class Awaiting(StrEnum):
    """项目上用户确认的待补文件（规则 4.1、6.2）。"""

    CONTRACT = "contract"
    ORDER = "order"


class ChangeType(StrEnum):
    """变更记录中一行的改动类型（规则 5.1）。"""

    ADDED = "added"
    MODIFIED = "modified"
    REMOVED = "removed"


class DeliveryEventType(StrEnum):
    """交付事件类型（规则 8.5）。"""

    INSTALLED = "installed"
    COMMISSIONED = "commissioned"
    ACCEPTED = "accepted"


class AuditPath(StrEnum):
    """写入经过的路径（规则 9.5）。导入流程、Agent 的写入在各自的版本中增加。"""

    MANUAL = "manual"


class AuditAction(StrEnum):
    """审计中一条记录的变化（规则 9.5）。"""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


def enum_check(column: str, enum: type[StrEnum]) -> CheckConstraint:
    """`CHECK (<列> IN (<枚举全部取值>))`，约束名 `ck_<表>_<列>_enum`。

    列为空时条件结果为 NULL，视为通过：可空列的"没写"不受影响。
    枚举类记在 `info["enum"]` 中，测试据此核对数据库中的取值清单与代码一致。
    """
    values = ", ".join(f"'{member.value}'" for member in enum)
    return CheckConstraint(f"{column} IN ({values})", name=f"{column}_enum", info={"enum": enum})
