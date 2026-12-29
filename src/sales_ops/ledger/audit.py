"""审计：主数据与事实的每次登记、修改、删除都留下记录，与业务改动在同一个事务中（规则 9.5）。

分工：
- 写入的入口（HTTP 接口的会话依赖；以后的导入流程、Agent 工具）用 `start_audit` 说明路径与原因；
- 数据变化由 `after_flush` 钩子从会话中取得，服务函数不写审计代码。没有说明的写入报错，不会漏记。

钩子只看得到经过会话的增删改，看不到数据库的级联删除与批量语句。所以服务层逐条删除子记录
（services._delete_children），也不写批量的 update()、delete()。

`ledger/__init__.py` 导入本模块：只要用到台账的模型，钩子就已登记。
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, event, insert, inspect
from sqlalchemy.orm import Session, SessionTransaction

from sales_ops.ledger import models as m
from sales_ops.ledger.vocab import AuditAction, AuditPath

# 要审计的表：聚合根，与随它一起写入的子表。
AUDITED_ROOTS = (
    "project",
    "customer",
    "product",
    "production_order",
    "shipment",
    "delivery_event",
    "payment_request",
    "payment_receipt",
)
AUDITED_CHILDREN = (
    "production_line",
    "production_allocation",
    "shipment_batch",
    "receipt_allocation",
)
AUDITED = frozenset(AUDITED_ROOTS + AUDITED_CHILDREN)

# 不审计的表逐个列明，新增的表必须归入其中一类（tests/test_audit.py 检查）。
EXEMPT = frozenset(
    {
        # 代码表：由迁移写入
        "country",
        "currency",
        # 合同层、订单层：V4 有写入路径时再加
        "contract",
        "contract_version",
        "contract_change",
        "contract_item",
        "contract_delivery",
        "contract_delivery_line",
        "contract_payment_term",
        "customer_order",
        "order_version",
        "order_change",
        "order_item",
        "order_delivery",
        "order_delivery_line",
        "order_payment_node",
        # 审计记录自身
        "audit_operation",
        "audit_change",
    }
)

_KEY = "ledger_audit"  # session.info 中的键
_SKIP = object()


class AuditError(RuntimeError):
    """程序错误：写入没有说明来源，或取不到改前的值。整个事务应回滚。"""


@dataclass
class _Context:
    """一个事务的审计上下文；第一次有改动时插入操作行，之后的 flush 共用它的 id。"""

    path: AuditPath
    reason: str | None
    operation_id: int | None = None


def start_audit(s: Session, path: AuditPath, reason: str | None = None) -> None:
    """说明这个会话接下来这一个事务的写入来自哪里、为什么。事务结束后失效。"""
    s.info[_KEY] = _Context(path, (reason or "").strip() or None)


def skip_audit(s: Session) -> None:
    """这个会话的写入不审计。只给演示数据与测试造数用。"""
    s.info[_KEY] = _SKIP


def clear_audit(s: Session) -> None:
    s.info.pop(_KEY, None)


# ---------- 整行的内容 ----------


def _plain(value: Any, column_type: Any) -> Any:
    """可存进 JSON 的形式，与 API 输出一致：小数按列的精度转成字符串，日期用 ISO 格式。"""
    if value is None:
        return None
    if isinstance(column_type, Numeric):
        return f"{Decimal(value):.{column_type.scale}f}"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _row(obj: Any, *, before: bool) -> dict[str, Any]:
    """一行的全部列。before=True 时取这次 flush 之前的值。"""
    state = inspect(obj)
    row = {}
    for attr in state.mapper.column_attrs:
        value = getattr(obj, attr.key)
        history = state.attrs[attr.key].history
        if before and history.added:
            if not history.deleted:
                # 对象过期后没有重新加载就赋值：会话不知道原来的值
                raise AuditError(f"{obj.__tablename__}.{attr.key} 取不到改前的值：先读出再修改")
            value = history.deleted[0]
        row[attr.key] = _plain(value, attr.columns[0].type)
    return row


def _changes(s: Session) -> list[dict[str, Any]]:
    """这次 flush 写入的、需要审计的变化。"""

    def audited(objects: Any) -> list[Any]:
        return [obj for obj in objects if obj.__tablename__ in AUDITED]

    found = [(AuditAction.CREATE, obj, None, _row(obj, before=False)) for obj in audited(s.new)]
    # dirty 是无序集合，要排序：先根后子，同一张表按 id
    for obj in sorted(
        audited(s.dirty),
        key=lambda o: (o.__tablename__ in AUDITED_CHILDREN, o.__tablename__, o.id),
    ):
        before, after = _row(obj, before=True), _row(obj, before=False)
        if before != after:  # 赋了相同的值也会进入 dirty
            found.append((AuditAction.UPDATE, obj, before, after))
    found += [(AuditAction.DELETE, obj, _row(obj, before=True), None) for obj in audited(s.deleted)]
    return [
        {
            "table_name": obj.__tablename__,
            "row_id": obj.id,
            "action": action,
            "before": before,
            "after": after,
        }
        for action, obj, before, after in found
    ]


# ---------- 钩子 ----------


@event.listens_for(Session, "after_flush")
def _record(s: Session, flush_context: Any) -> None:
    """SQL 已发出、改前的值还没清掉时执行。用 Core 语句插入：flush 过程中不能往会话里加对象。"""
    context = s.info.get(_KEY)
    if context is _SKIP:
        return
    changes = _changes(s)
    if not changes:
        return
    if context is None:
        tables = "、".join(sorted({c["table_name"] for c in changes}))
        raise AuditError(f"写入 {tables} 之前没有调用 start_audit 说明来源")
    connection = s.connection()
    if context.operation_id is None:
        context.operation_id = connection.scalar(
            insert(m.AuditOperation)
            .values(path=context.path, reason=context.reason)
            .returning(m.AuditOperation.id)
        )
    rows = [{"operation_id": context.operation_id, **change} for change in changes]
    connection.execute(insert(m.AuditChange), rows)


@event.listens_for(Session, "after_transaction_end")
def _forget(s: Session, transaction: SessionTransaction) -> None:
    """上下文只管一个事务：下一个事务要重新说明。"""
    if transaction.parent is None and isinstance(s.info.get(_KEY), _Context):
        clear_audit(s)
