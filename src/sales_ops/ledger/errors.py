"""业务台账的错误：服务层抛出，调用方（HTTP 接口、以后的导入流程与 Agent 工具）按类型与 `code` 区分。

不依赖 HTTP：状态码由接口层按类型决定。`detail` 给人（和 LLM）看，写清错在哪；程序按 `code` 判断。
数据库约束错误由 `from_integrity_error` 转换成这里的类型，只给约束名，不带 SQL 与原始报错。
"""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, OperationalError

# 表的中文名：错误消息中指明"被谁引用"。
TABLE_LABELS = {
    "country": "国家",
    "currency": "币种",
    "project": "项目",
    "customer": "客户",
    "product": "产品",
    "contract": "合同",
    "contract_version": "合同版本",
    "contract_change": "合同变更记录",
    "contract_item": "合同明细",
    "contract_delivery": "合同批次",
    "contract_delivery_line": "合同批次明细",
    "contract_payment_term": "合同付款条款",
    "customer_order": "订单",
    "order_version": "订单版本",
    "order_change": "订单变更记录",
    "order_item": "订单明细",
    "order_delivery": "订单批次",
    "order_delivery_line": "订单批次明细",
    "order_payment_node": "付款节点",
    "production_order": "生产订单",
    "production_line": "生产明细",
    "production_allocation": "生产分配",
    "shipment": "出运",
    "shipment_batch": "出运批次",
    "delivery_event": "交付事件",
    "payment_request": "请款",
    "payment_receipt": "到账",
    "receipt_allocation": "到账分配",
}

# 手工登记可能撞上的唯一约束：配中文说明。其余唯一约束给出约束名。
DUPLICATE_MESSAGES = {
    "uq_project_code": "项目编号已存在",
    "uq_product_model": "产品型号已存在",
    "uq_production_order_production_no": "生产订单号已存在",
    "uq_shipment_shipment_no": "出运编号已存在",
    "uq_shipment_batch_order_delivery_id": "这一批已在另一次出运中（规则 8.2）",
    "uq_delivery_event_order_delivery_id_event_type": "这一批已登记过这种交付事件（规则 8.6）",
    "uq_production_allocation_line_pair": "同一行生产明细对同一批次明细只能分配一次",
    "uq_receipt_allocation_receipt_id_order_payment_node_id": "同一笔到账对同一个节点只能分配一次",
}


# 写入时检查的规则：错误代码 → 规则编号（docs/business-rules.md；"ER 图"指 docs/business-model.mmd）。
RULES = {
    "children_required": "ER 图",
    "ownership_immutable": "9.3",
    "actual_date_in_future": "9.1",
    "receipt_customer_mismatch": "7.12",
    "receipt_currency_mismatch": "7.12",
    "receipt_not_fully_allocated": "7.12",
    "node_over_received": "7.13",
    "cross_project_batch": "2.4",
    "production_product_mismatch": "8.4",
    "production_allocation_mismatch": "8.12",
    "batch_line_over_produced": "8.13",
    "delivery_date_not_d_group": "8.8",
    "customs_date_not_ddp": "8.8",
    "delivery_steps_out_of_order": "8.11",
    "version_conflict": "9.4",
}


# 上层没有单独检查、由 CHECK 约束拦下的情况：配中文说明。
CHECK_MESSAGES = {
    "ck_production_order_completed_after_issued": "生产订单的实际完成日期早于下达日期",
}


def table_label(table: str | None) -> str:
    return TABLE_LABELS.get(table or "", table or "其他记录")


class LedgerError(Exception):
    """业务台账错误的基类。`code` 给程序判断，`detail` 给人看。"""

    code: str = "ledger_error"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFound(LedgerError):
    """按 id 要操作的记录不存在（接口中是路径里的资源）。"""

    code = "not_found"

    def __init__(self, table: str, id: Any) -> None:
        super().__init__(f"{table_label(table)} {id} 不存在")
        self.table, self.id = table, id


class ReferenceNotFound(LedgerError):
    """输入中引用的记录不存在。`field` 是输入中的字段路径，如 ("country",)。"""

    code = "reference_not_found"

    def __init__(self, field: Sequence[str | int], table: str, value: Any) -> None:
        super().__init__(f"{'.'.join(map(str, field))}：{table_label(table)} {value} 不存在")
        self.field, self.table, self.value = tuple(field), table, value


class RuleViolation(LedgerError):
    """违反 business-rules.md 中的规则；`rule` 是规则编号。"""

    def __init__(self, code: str, rule: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.rule = code, rule


def violation(code: str, detail: str) -> RuleViolation:
    """按 RULES 补上规则编号。用法：`raise violation("node_over_received", "……")`。"""
    return RuleViolation(code, RULES[code], detail)


class VersionConflict(LedgerError):
    """修改、删除时说明了依据的版本，而记录之后被改过（规则 9.4）。

    `current` 是当前的完整记录。服务端不自动合并或重试：要看过最新数据再决定怎么改。
    """

    code = "version_conflict"
    rule = RULES[code]

    def __init__(self, table: str, id: Any, expected: int, version: int, current: BaseModel):
        super().__init__(
            f"{table_label(table)} {id} 已被改过：你依据的是第 {expected} 版，现在是第 {version} 版"
        )
        self.expected, self.version, self.current = expected, version, current


class ConstraintError(LedgerError):
    """到了数据库才被拦下的约束错误；`constraint` 是约束名（design.md 第 4 节的命名约定）。"""

    def __init__(self, constraint: str | None, detail: str) -> None:
        super().__init__(detail)
        self.constraint = constraint


class Duplicate(ConstraintError):
    code = "duplicate"


class StillReferenced(ConstraintError):
    code = "still_referenced"


class ConstraintViolation(ConstraintError):
    """CHECK、非空、写入时的外键：说明上层校验漏了一种情况，应补测试。"""

    code = "constraint_violation"


class Busy(LedgerError):
    """等别的事务释放锁超时，或与别的事务死锁：没有写入任何改动，稍后重试即可。

    加锁顺序统一（services 开头的约定），死锁不应出现；出现说明有代码没按约定加锁。
    """

    code = "busy"


BUSY_MESSAGES = {
    "55P03": "记录正被另一个操作占用，等待超时；请稍后重试",
    "40P01": "与另一个操作互相等待（死锁），已取消；请稍后重试",
}


def from_operational_error(exc: OperationalError) -> Busy | None:
    """等锁超时与死锁转换成 Busy；其余（如连接断开）返回 None，由调用方原样抛出。"""
    message = BUSY_MESSAGES.get(getattr(exc.orig, "sqlstate", None))
    return Busy(message) if message else None


def from_integrity_error(exc: IntegrityError, *, deleting: bool) -> ConstraintError:
    """按 SQLSTATE 转换。

    删除仍被引用的行：外键为 RESTRICT 时报 23001，为 NO ACTION 时报 23503。23503 也可能是
    写入时引用的行不存在，数据库区分不了，看触发它的操作：删除时为"仍被引用"。
    """
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None)
    diag = getattr(orig, "diag", None)
    constraint = getattr(diag, "constraint_name", None)
    table = getattr(diag, "table_name", None)

    if sqlstate == "23505":
        return Duplicate(constraint, DUPLICATE_MESSAGES.get(constraint, "与已有记录重复"))
    if sqlstate == "23001" or (sqlstate == "23503" and deleting):
        return StillReferenced(constraint, f"仍被{table_label(table)}引用，不能删除")
    if sqlstate == "23502":
        column = getattr(diag, "column_name", None)
        return ConstraintViolation(f"{table}.{column}", f"{table_label(table)}的 {column} 不能为空")
    if sqlstate == "23503":
        return ConstraintViolation(constraint, "引用的记录不存在")
    return ConstraintViolation(constraint, CHECK_MESSAGES.get(constraint, "违反数据库约束"))
