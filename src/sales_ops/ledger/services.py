"""业务台账的写入：主数据与事实的新建、修改、删除，以及写入时的规则检查。

约定（docs/archive/changes/v1.3.md "事务"）：
- 服务函数只 flush，不提交：事务边界由调用方决定（HTTP 接口一个请求一个事务；以后的导入流程
  可以把多次写入放进一个事务）。
- 输入是 schemas 中的写入模型，输出是输出模型；错误是 ledger.errors 中的异常，不是 HTTP 异常。
- 引用的记录不存在时先查出并抛 ReferenceNotFound，指出是输入中的哪个字段；数据库约束是最后一道防线，
  flush 时的约束错误转换成 Duplicate / StillReferenced / ConstraintViolation。
- 事实的规则检查（_check_xxx）在写入之前进行，对象是写入后的完整状态：新建时就是输入，修改时是
  现有记录合并输入（_merged）。新建与修改因此共用同一份检查；被拒绝时会话里没有任何改动。
- 修改与删除先锁根（_open），再核对版本号；expected_version 不设默认值，传 None 表示有意不核对
  （规则 9.4）。修改经 _Edit.flush 写入：有实际改动时根的版本号加 1，只改了子记录也算。
- 跨聚合的规则（7.13、8.11、8.13）在检查之前先锁闸门（_lock_gates）：几个聚合共同指向的那一行。
  加锁只用 _lock_root 与 _lock_gates，顺序为先根、再闸门，同一种闸门按 id 从小到大。
  新增会影响这几条规则的写入时，也要先锁对应的闸门。
- 审计由 ledger.audit 的钩子记录，服务函数不写审计代码；为了让钩子看得到，子记录逐条删除
  （_delete_children），不写批量的 update()、delete() 语句。
- 一次违反多条规则时返回第一条：先查输入自身（至少一条子记录、重复、实际日期），再查与别的记录的关系。
"""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m
from sales_ops.ledger.errors import (
    DUPLICATE_MESSAGES,
    Duplicate,
    NotFound,
    ReferenceNotFound,
    VersionConflict,
    from_integrity_error,
    from_operational_error,
    violation,
)
from sales_ops.ledger.queries import (
    get_customer,
    get_delivery_event,
    get_payment_request,
    get_product,
    get_production_order,
    get_project_summary,
    get_receipt,
    get_shipment,
)
from sales_ops.ledger.schemas import (
    CustomerCreate,
    CustomerOut,
    CustomerUpdate,
    DeliveryEventCreate,
    DeliveryEventOut,
    DeliveryEventUpdate,
    PaymentRequestCreate,
    PaymentRequestOut,
    PaymentRequestUpdate,
    ProductCreate,
    ProductionOrderCreate,
    ProductionOrderDetail,
    ProductionOrderUpdate,
    ProductOut,
    ProductUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    ReceiptCreate,
    ReceiptDetail,
    ReceiptUpdate,
    ShipmentCreate,
    ShipmentDetail,
    ShipmentUpdate,
)
from sales_ops.ledger.vocab import D_GROUP, Incoterm

# ---------- 通用 ----------


@contextmanager
def _database_errors(*, deleting: bool = False) -> Iterator[None]:
    """数据库的约束错误、等锁超时与死锁转换成业务错误。"""
    try:
        yield
    except IntegrityError as exc:
        raise from_integrity_error(exc, deleting=deleting) from exc
    except OperationalError as exc:
        busy = from_operational_error(exc)
        if busy is None:
            raise
        raise busy from exc


def _flush(s: Session, *, deleting: bool = False) -> None:
    with _database_errors(deleting=deleting):
        s.flush()


def _require(s: Session, model: type, key: Any, field: Sequence[str | int]) -> Any:
    """输入中引用的记录必须存在。"""
    obj = s.get(model, key)
    if obj is None:
        raise ReferenceNotFound(field, model.__tablename__, key)
    return obj


def _changes(data: BaseModel) -> dict[str, Any]:
    """修改请求中客户端实际传了的字段（JSON Merge Patch：传 null 是清空，不传是不变）。"""
    return data.model_dump(exclude_unset=True)


def _apply(obj: Any, changes: dict[str, Any]) -> None:
    for field, value in changes.items():
        setattr(obj, field, value)


# ---------- 锁与版本号 ----------

LOCK = {"key_share": True}  # FOR NO KEY UPDATE
# 锁住闸门之后读别的聚合：会话中已有的对象可能是锁住之前读的，用查到的值覆盖。
FRESH = {"populate_existing": True}


def _lock_root(s: Session, model: type, id: int) -> Any:
    """锁住聚合根并读出最新的一行：同一聚合的修改、删除从这里起排队，直到事务结束。

    锁的强度是 FOR NO KEY UPDATE：与普通的 UPDATE 相同，不挡别处插入引用这一行的记录。
    会话中之前读过的对象可能已经过时，先让它们失效，锁住之后读到的才是最新的。
    """
    _flush(s)
    s.expire_all()
    with _database_errors():
        root = s.get(model, id, populate_existing=True, with_for_update=LOCK)
    if root is None:
        raise NotFound(model.__tablename__, id)
    return root


def _lock_gates(s: Session, model: type, ids: Iterable[int]) -> None:
    """锁住闸门：受同一条规则约束的写入都先锁这些行，因此一个一个地检查和写入。

    必须在规则检查的查询之前调用；读已提交下，拿到锁之后的查询看得到前一个事务的结果。
    不存在的 id 锁不到任何行，由随后的检查报错。
    """
    stmt = select(model.id).where(model.id.in_(set(ids))).order_by(model.id).with_for_update(**LOCK)
    with _database_errors():
        s.execute(stmt).all()


@dataclass(frozen=True)
class _Edit:
    """一次修改：已锁住的根，与锁住时读到的版本号。"""

    s: Session
    root: Any
    base_version: int

    def flush(self) -> None:
        """有实际改动时根的版本号加 1，再写入。一次修改中可以调用多次，版本号只加一次。"""
        s = self.s
        if s.new or s.deleted or any(s.is_modified(obj) for obj in s.dirty):
            self.root.version = self.base_version + 1
        _flush(s)


def _open(
    s: Session,
    model: type,
    id: int,
    expected_version: int | None,
    read: Callable[[Session, int], BaseModel],
) -> _Edit:
    """修改、删除的第一步：锁根，核对版本号。`read` 读出冲突时返回的当前记录。"""
    root = _lock_root(s, model, id)
    if expected_version is not None and expected_version != root.version:
        raise VersionConflict(model.__tablename__, id, expected_version, root.version, read(s, id))
    return _Edit(s, root, root.version)


def _delete(
    s: Session,
    model: type,
    id: int,
    expected_version: int | None,
    read: Callable[[Session, int], BaseModel],
) -> None:
    """删除一行与它的子记录；仍被别处引用时抛 StillReferenced。"""
    root = _open(s, model, id, expected_version, read).root
    _delete_children(s, [root], lambda: _flush(s))
    s.delete(root)
    _flush(s, deleting=True)


# 聚合内的归属：父 → 子表中指向父的列
CHILDREN = {
    m.PaymentReceipt: m.ReceiptAllocation.receipt_id,
    m.Shipment: m.ShipmentBatch.shipment_id,
    m.ProductionOrder: m.ProductionLine.production_order_id,
    m.ProductionLine: m.ProductionAllocation.production_line_id,
}


def _delete_children(s: Session, parents: Sequence[Any], flush: Callable[[], None]) -> None:
    """逐条删除子记录，从最下一层开始，每层写入一次。

    外键的 CASCADE 也会删掉它们，但审计的钩子看不到数据库的级联。
    """
    parent_col = CHILDREN.get(type(parents[0])) if parents else None
    if parent_col is None:
        return
    with s.no_autoflush:
        stmt = select(parent_col.class_).where(parent_col.in_([p.id for p in parents]))
        children = list(s.scalars(stmt))
    _delete_children(s, children, flush)
    for child in children:
        s.delete(child)
    flush()


# ---------- 事实：通用 ----------


def _merged(current: Any, data: BaseModel) -> Any:
    """修改后的完整状态：现有记录的详情，换上客户端传了的字段。只供检查使用，不写入。"""
    return current.model_copy(update={f: getattr(data, f) for f in data.model_fields_set})


def _sync_children(
    s: Session,
    parent_col: Any,
    parent_id: int,
    key: str,
    rows: list[dict[str, Any]],
    flush: Callable[[], None],
) -> list[Any]:
    """子记录整体替换：按 key 对上的原行原地更新（id 不变），新的插入，没出现的删除。

    新建时没有原行，全部插入。rows 中的 key 不重复，由调用方先检查。返回的对象与 rows 顺序一致。
    flush 只在删除的行还有下一层子记录时用到。
    """
    model = parent_col.class_
    with s.no_autoflush:
        stmt = select(model).where(parent_col == parent_id)
        existing = {getattr(obj, key): obj for obj in s.scalars(stmt)}
    result = []
    for row in rows:
        obj = existing.pop(row.get(key), None)
        if obj is None:
            obj = model(**{parent_col.key: parent_id}, **row)
            s.add(obj)
        else:
            _apply(obj, row)
        result.append(obj)
    removed = list(existing.values())
    _delete_children(s, removed, flush)
    for obj in removed:
        s.delete(obj)
    return result


def _reread(s: Session, id: int, read: Callable[[Session, int], Any]) -> Any:
    """返回值从数据库重新读取：数值精度与之后的查询一致。"""
    s.expire_all()
    return read(s, id)


def _check_children(rows: Sequence[Any], what: str) -> None:
    if not rows:
        raise violation("children_required", f"{what}至少要有一条")


def _check_no_repeats(field: str, values: Iterable[Any], constraint: str) -> None:
    """同一请求的子记录中，匹配键不能重复。"""
    seen = set()
    for value in values:
        if value in seen:
            raise Duplicate(constraint, f"{field} {value} 在请求中重复")
        seen.add(value)


def _check_actual_dates(today: date, dates: Iterable[tuple[str, date | None]]) -> None:
    """登记为"实际"的日期不晚于当天（规则 9.1）。"""
    for label, value in dates:
        if value is not None and value > today:
            raise violation("actual_date_in_future", f"{label} {value} 晚于今天 {today}")


def _check_same_project(what: str, project_id: int, expected: int) -> None:
    """出运与生产订单只含本项目的批次（规则 2.4）。"""
    if project_id != expected:
        raise violation("cross_project_batch", f"{what} 属于项目 {project_id}，不是 {expected}")


# 一批货的交付环节，按先后顺序（规则 8.11）。前三个取自出运，送达取自出运批次，后三个是交付事件。
DELIVERY_STEPS = {
    "shipped": "交出",
    "arrived": "到港",
    "customs_cleared": "清关",
    "delivered": "送达",
    "installed": "安装完成",
    "commissioned": "上线投运",
    "accepted": "验收",
}


def _shipment_steps(shipment: Any, batch: Any) -> dict[str, date | None]:
    """出运记录中的环节日期。清关等运输节点由同一次出运的各批共用（规则 8.10）。"""
    return {
        "shipped": shipment.shipped_on,
        "arrived": shipment.arrived_on,
        "customs_cleared": shipment.customs_cleared_on,
        "delivered": batch.delivered_on,
    }


def _check_delivery_steps(order_delivery_id: int, steps: dict[str, date | None]) -> None:
    """已登记日期的环节，后面的不早于前面的；没有日期的跳过。相邻两个都满足，任意两个就都满足。"""
    recorded = [(label, steps[k]) for k, label in DELIVERY_STEPS.items() if steps.get(k)]
    for (earlier, d1), (later, d2) in pairwise(recorded):
        if d2 < d1:
            raise violation(
                "delivery_steps_out_of_order",
                f"订单批次 {order_delivery_id} 的{later}日 {d2} 早于{earlier}日 {d1}",
            )


# ---------- 项目 ----------


def create_project(s: Session, data: ProjectCreate) -> ProjectOut:
    project = m.Project(**data.model_dump())
    s.add(project)
    _flush(s)
    return ProjectOut.model_validate(project)


def update_project(
    s: Session, id: int, data: ProjectUpdate, *, expected_version: int | None
) -> ProjectOut:
    edit = _open(s, m.Project, id, expected_version, get_project_summary)
    _apply(edit.root, _changes(data))
    edit.flush()
    return ProjectOut.model_validate(edit.root)


def delete_project(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.Project, id, expected_version, get_project_summary)


# ---------- 客户 ----------


def create_customer(s: Session, data: CustomerCreate) -> CustomerOut:
    _require(s, m.Country, data.country, ("country",))
    customer = m.Customer(**data.model_dump())
    s.add(customer)
    _flush(s)
    return CustomerOut.model_validate(customer)


def update_customer(
    s: Session, id: int, data: CustomerUpdate, *, expected_version: int | None
) -> CustomerOut:
    edit = _open(s, m.Customer, id, expected_version, get_customer)
    changes = _changes(data)
    if "country" in changes:
        _require(s, m.Country, changes["country"], ("country",))
    _apply(edit.root, changes)
    edit.flush()
    return CustomerOut.model_validate(edit.root)


def delete_customer(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.Customer, id, expected_version, get_customer)


# ---------- 产品 ----------


def create_product(s: Session, data: ProductCreate) -> ProductOut:
    product = m.Product(**data.model_dump())
    s.add(product)
    _flush(s)
    return ProductOut.model_validate(product)


def update_product(
    s: Session, id: int, data: ProductUpdate, *, expected_version: int | None
) -> ProductOut:
    edit = _open(s, m.Product, id, expected_version, get_product)
    _apply(edit.root, _changes(data))
    edit.flush()
    return ProductOut.model_validate(edit.root)


def delete_product(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.Product, id, expected_version, get_product)


# ---------- 到账与分配（规则 7.8、7.12、7.13） ----------


def _check_receipt(
    s: Session, receipt: ReceiptCreate | ReceiptDetail, today: date, receipt_id: int | None = None
) -> None:
    allocations = receipt.allocations
    _check_children(allocations, "到账的分配")
    _check_no_repeats(
        "order_payment_node_id",
        (a.order_payment_node_id for a in allocations),
        "uq_receipt_allocation_receipt_id_order_payment_node_id",
    )
    _check_actual_dates(today, [("到账日", receipt.received_on)])
    _require(s, m.Customer, receipt.customer_id, ("customer_id",))
    _require(s, m.Currency, receipt.currency, ("currency",))

    node_ids = [a.order_payment_node_id for a in allocations]
    nodes = {
        row.id: row
        for row in s.execute(
            select(
                m.OrderPaymentNode.id,
                m.OrderPaymentNode.amount,
                m.CustomerOrder.customer_id,
                m.CustomerOrder.currency,
            )
            .join(m.CustomerOrder, m.CustomerOrder.id == m.OrderPaymentNode.order_id)
            .where(m.OrderPaymentNode.id.in_(node_ids))
        )
    }
    for i, node_id in enumerate(node_ids):
        if node_id not in nodes:
            field = ("allocations", i, "order_payment_node_id")
            raise ReferenceNotFound(field, "order_payment_node", node_id)
    for node in nodes.values():
        if node.customer_id != receipt.customer_id:
            raise violation(
                "receipt_customer_mismatch",
                f"付款节点 {node.id} 属于客户 {node.customer_id}，到账来自客户 {receipt.customer_id}",
            )
    for node in nodes.values():
        if node.currency != receipt.currency:
            raise violation(
                "receipt_currency_mismatch",
                f"付款节点 {node.id} 的订单币种为 {node.currency}，到账币种为 {receipt.currency}",
            )

    allocated = sum((a.amount for a in allocations), Decimal(0))
    if allocated != receipt.amount:
        raise violation(
            "receipt_not_fully_allocated",
            f"到账金额 {receipt.amount:.2f}，分配之和 {allocated:.2f}，两者必须相等",
        )

    # 其他到账已分给这些节点的金额；修改时不算这笔到账原来的分配。
    stmt = (
        select(m.ReceiptAllocation.order_payment_node_id, func.sum(m.ReceiptAllocation.amount))
        .where(m.ReceiptAllocation.order_payment_node_id.in_(node_ids))
        .group_by(m.ReceiptAllocation.order_payment_node_id)
    )
    if receipt_id is not None:
        stmt = stmt.where(m.ReceiptAllocation.receipt_id != receipt_id)
    others = {node_id: amount for node_id, amount in s.execute(stmt)}
    for a in allocations:
        node, other = nodes[a.order_payment_node_id], others.get(a.order_payment_node_id, 0)
        if other + a.amount > node.amount:
            raise violation(
                "node_over_received",
                f"付款节点 {node.id} 应收 {node.amount:.2f}，其他到账已分 {other:.2f}，"
                f"这笔再分 {a.amount:.2f} 就超过应收",
            )


def _write_allocations(
    s: Session,
    receipt_id: int,
    data: ReceiptCreate | ReceiptUpdate,
    flush: Callable[[], None],
) -> None:
    _sync_children(
        s,
        m.ReceiptAllocation.receipt_id,
        receipt_id,
        "order_payment_node_id",
        [a.model_dump() for a in data.allocations],
        flush,
    )


def _lock_nodes(s: Session, receipt: ReceiptCreate | ReceiptDetail) -> None:
    """规则 7.13 的闸门：修改后分到的付款节点。"""
    _lock_gates(s, m.OrderPaymentNode, (a.order_payment_node_id for a in receipt.allocations))


def create_receipt(s: Session, data: ReceiptCreate, *, today: date) -> ReceiptDetail:
    _lock_nodes(s, data)
    _check_receipt(s, data, today)
    receipt = m.PaymentReceipt(**data.model_dump(exclude={"allocations"}))
    s.add(receipt)
    _flush(s)
    receipt_id = receipt.id
    _write_allocations(s, receipt_id, data, lambda: _flush(s))
    _flush(s)
    return _reread(s, receipt_id, get_receipt)


def update_receipt(
    s: Session, id: int, data: ReceiptUpdate, *, today: date, expected_version: int | None
) -> ReceiptDetail:
    edit = _open(s, m.PaymentReceipt, id, expected_version, get_receipt)
    merged = _merged(get_receipt(s, id), data)
    _lock_nodes(s, merged)
    _check_receipt(s, merged, today, receipt_id=id)
    changes = _changes(data)
    changes.pop("allocations", None)
    _apply(edit.root, changes)
    if "allocations" in data.model_fields_set:
        _write_allocations(s, id, data, edit.flush)
    edit.flush()
    return _reread(s, id, get_receipt)


def delete_receipt(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.PaymentReceipt, id, expected_version, get_receipt)


# ---------- 请款（规则 7.8） ----------


def create_payment_request(
    s: Session, data: PaymentRequestCreate, *, today: date
) -> PaymentRequestOut:
    _check_actual_dates(today, [("请款日", data.requested_on)])
    _require(s, m.OrderPaymentNode, data.order_payment_node_id, ("order_payment_node_id",))
    request = m.PaymentRequest(**data.model_dump())
    s.add(request)
    _flush(s)
    return PaymentRequestOut.model_validate(request)


def update_payment_request(
    s: Session, id: int, data: PaymentRequestUpdate, *, today: date, expected_version: int | None
) -> PaymentRequestOut:
    edit = _open(s, m.PaymentRequest, id, expected_version, get_payment_request)
    _check_actual_dates(today, [("请款日", _merged(get_payment_request(s, id), data).requested_on)])
    _apply(edit.root, _changes(data))
    edit.flush()
    return PaymentRequestOut.model_validate(edit.root)


def delete_payment_request(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.PaymentRequest, id, expected_version, get_payment_request)


# ---------- 交付事件（规则 8.5、8.6、8.11） ----------


def _check_delivery_event(
    s: Session,
    event: DeliveryEventCreate | DeliveryEventOut,
    today: date,
    event_id: int | None = None,
) -> None:
    batch_id = event.order_delivery_id
    _check_actual_dates(today, [(f"{DELIVERY_STEPS[event.event_type]}日", event.occurred_on)])
    _require(s, m.OrderDelivery, batch_id, ("order_delivery_id",))

    others = {
        e.event_type: e
        for e in s.scalars(
            select(m.DeliveryEvent).filter_by(order_delivery_id=batch_id), execution_options=FRESH
        )
        if e.id != event_id
    }
    if event.event_type in others:
        # 先于环节先后检查：第二次验收应报"已登记过"，而不是日期先后。
        constraint = "uq_delivery_event_order_delivery_id_event_type"
        raise Duplicate(constraint, DUPLICATE_MESSAGES[constraint])

    steps = {event_type: e.occurred_on for event_type, e in others.items()}
    steps[event.event_type] = event.occurred_on
    shipped = s.execute(
        select(m.Shipment, m.ShipmentBatch)
        .join(m.ShipmentBatch, m.ShipmentBatch.shipment_id == m.Shipment.id)
        .where(m.ShipmentBatch.order_delivery_id == batch_id),
        execution_options=FRESH,
    ).one_or_none()
    if shipped is not None:
        steps |= _shipment_steps(*shipped)
    _check_delivery_steps(batch_id, steps)


def create_delivery_event(
    s: Session, data: DeliveryEventCreate, *, today: date
) -> DeliveryEventOut:
    _lock_gates(s, m.OrderDelivery, [data.order_delivery_id])  # 规则 8.11
    _check_delivery_event(s, data, today)
    event = m.DeliveryEvent(**data.model_dump())
    s.add(event)
    _flush(s)
    return DeliveryEventOut.model_validate(event)


def update_delivery_event(
    s: Session, id: int, data: DeliveryEventUpdate, *, today: date, expected_version: int | None
) -> DeliveryEventOut:
    edit = _open(s, m.DeliveryEvent, id, expected_version, get_delivery_event)
    merged = _merged(get_delivery_event(s, id), data)
    _lock_gates(s, m.OrderDelivery, [merged.order_delivery_id])  # 规则 8.11
    _check_delivery_event(s, merged, today, event_id=id)
    _apply(edit.root, _changes(data))
    edit.flush()
    return DeliveryEventOut.model_validate(edit.root)


def delete_delivery_event(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.DeliveryEvent, id, expected_version, get_delivery_event)


# ---------- 出运与批次（规则 2.4、8.8、8.11） ----------


def _check_shipment(s: Session, shipment: ShipmentCreate | ShipmentDetail, today: date) -> None:
    batches = shipment.batches
    _check_children(batches, "出运的批次")
    _check_no_repeats(
        "order_delivery_id",
        (b.order_delivery_id for b in batches),
        "uq_shipment_batch_order_delivery_id",
    )
    _check_actual_dates(
        today,
        [
            ("提出出运要求日", shipment.requested_on),
            ("交出日", shipment.shipped_on),
            ("到港日", shipment.arrived_on),
            ("清关日", shipment.customs_cleared_on),
            *((f"订单批次 {b.order_delivery_id} 的送达日", b.delivered_on) for b in batches),
        ],
    )
    _require(s, m.Project, shipment.project_id, ("project_id",))

    ids = [b.order_delivery_id for b in batches]
    orders = {
        row.id: row
        for row in s.execute(
            select(m.OrderDelivery.id, m.CustomerOrder.project_id, m.CustomerOrder.incoterm)
            .join(m.CustomerOrder, m.CustomerOrder.id == m.OrderDelivery.order_id)
            .where(m.OrderDelivery.id.in_(ids))
        )
    }
    for i, id in enumerate(ids):
        if id not in orders:
            raise ReferenceNotFound(("batches", i, "order_delivery_id"), "order_delivery", id)
    for id in ids:
        _check_same_project(f"订单批次 {id}", orders[id].project_id, shipment.project_id)

    for b in batches:
        incoterm = orders[b.order_delivery_id].incoterm
        if (b.est_delivered_on or b.delivered_on) and incoterm not in D_GROUP:
            raise violation(
                "delivery_date_not_d_group",
                f"订单批次 {b.order_delivery_id} 的贸易术语为 {incoterm or '空'}，"
                "只有 D 组（DAP、DPU、DDP）才填写送达日",
            )
    if shipment.customs_cleared_on and Incoterm.DDP not in {o.incoterm for o in orders.values()}:
        raise violation("customs_date_not_ddp", "出运中没有 DDP 的批次，不填写清关日")

    events: dict[int, dict[str, date]] = {id: {} for id in ids}
    stmt = select(m.DeliveryEvent).where(m.DeliveryEvent.order_delivery_id.in_(ids))
    for e in s.scalars(stmt, execution_options=FRESH):
        events[e.order_delivery_id][e.event_type] = e.occurred_on
    for b in batches:
        steps = _shipment_steps(shipment, b) | events[b.order_delivery_id]
        _check_delivery_steps(b.order_delivery_id, steps)


def _write_batches(
    s: Session,
    shipment_id: int,
    data: ShipmentCreate | ShipmentUpdate,
    flush: Callable[[], None],
) -> None:
    _sync_children(
        s,
        m.ShipmentBatch.shipment_id,
        shipment_id,
        "order_delivery_id",
        [b.model_dump() for b in data.batches],
        flush,
    )


def _lock_batches(s: Session, shipment: ShipmentCreate | ShipmentDetail) -> None:
    """规则 8.11 的闸门：修改后的各批。移出的批次只会少几个日期，不会违反先后，不用锁。"""
    _lock_gates(s, m.OrderDelivery, (b.order_delivery_id for b in shipment.batches))


def create_shipment(s: Session, data: ShipmentCreate, *, today: date) -> ShipmentDetail:
    _lock_batches(s, data)
    _check_shipment(s, data, today)
    shipment = m.Shipment(**data.model_dump(exclude={"batches"}))
    s.add(shipment)
    _flush(s)
    shipment_id = shipment.id
    _write_batches(s, shipment_id, data, lambda: _flush(s))
    _flush(s)
    return _reread(s, shipment_id, get_shipment)


def update_shipment(
    s: Session, id: int, data: ShipmentUpdate, *, today: date, expected_version: int | None
) -> ShipmentDetail:
    edit = _open(s, m.Shipment, id, expected_version, get_shipment)
    merged = _merged(get_shipment(s, id), data)
    _lock_batches(s, merged)
    _check_shipment(s, merged, today)
    changes = _changes(data)
    changes.pop("batches", None)
    _apply(edit.root, changes)
    if "batches" in data.model_fields_set:
        _write_batches(s, id, data, edit.flush)
    edit.flush()
    return _reread(s, id, get_shipment)


def delete_shipment(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.Shipment, id, expected_version, get_shipment)


# ---------- 生产订单、明细与分配（规则 2.4、8.4、8.12、8.13） ----------


def _check_production_order(
    s: Session,
    order: ProductionOrderCreate | ProductionOrderDetail,
    today: date,
    order_id: int | None = None,
) -> None:
    lines = order.lines
    _check_children(lines, "生产订单的明细")
    for i, line in enumerate(lines, 1):
        _check_children(line.allocations, f"第 {i} 行生产明细的分配")
        _check_no_repeats(
            f"第 {i} 行生产明细的 order_delivery_line_id",
            (a.order_delivery_line_id for a in line.allocations),
            "uq_production_allocation_line_pair",
        )
    _check_actual_dates(
        today, [("生产下达日", order.issued_on), ("生产完成日", order.completed_on)]
    )
    _require(s, m.Project, order.project_id, ("project_id",))
    for i, line in enumerate(lines):
        _require(s, m.Product, line.product_id, ("lines", i, "product_id"))

    # 分配指向的批次明细：数量，所在订单的项目，所在订单明细的产品
    ids = {a.order_delivery_line_id for line in lines for a in line.allocations}
    targets = {
        row.id: row
        for row in s.execute(
            select(
                m.OrderDeliveryLine.id,
                m.OrderDeliveryLine.quantity,
                m.CustomerOrder.project_id,
                m.OrderItem.product_id,
            )
            .join(m.OrderItem, m.OrderItem.id == m.OrderDeliveryLine.order_item_id)
            .join(m.CustomerOrder, m.CustomerOrder.id == m.OrderDeliveryLine.order_id)
            .where(m.OrderDeliveryLine.id.in_(ids))
        )
    }
    for i, line in enumerate(lines):
        for j, a in enumerate(line.allocations):
            if a.order_delivery_line_id not in targets:
                field = ("lines", i, "allocations", j, "order_delivery_line_id")
                raise ReferenceNotFound(field, "order_delivery_line", a.order_delivery_line_id)
    for id, target in targets.items():
        _check_same_project(f"订单批次明细 {id}", target.project_id, order.project_id)

    for i, line in enumerate(lines, 1):
        for a in line.allocations:
            product_id = targets[a.order_delivery_line_id].product_id
            if product_id != line.product_id:
                raise violation(
                    "production_product_mismatch",
                    f"第 {i} 行生产明细的产品为 {line.product_id}，"
                    f"订单批次明细 {a.order_delivery_line_id} 的产品为 {product_id}",
                )
    for i, line in enumerate(lines, 1):
        allocated = sum((a.quantity for a in line.allocations), Decimal(0))
        if allocated != line.quantity:
            raise violation(
                "production_allocation_mismatch",
                f"第 {i} 行生产明细的数量为 {line.quantity:.3f}，"
                f"分配之和 {allocated:.3f}，两者必须相等",
            )

    # 其他生产订单已分配给这些批次明细的数量；修改时不算这张生产订单原来的分配。
    stmt = (
        select(
            m.ProductionAllocation.order_delivery_line_id, func.sum(m.ProductionAllocation.quantity)
        )
        .where(m.ProductionAllocation.order_delivery_line_id.in_(ids))
        .group_by(m.ProductionAllocation.order_delivery_line_id)
    )
    if order_id is not None:
        stmt = stmt.join(
            m.ProductionLine, m.ProductionLine.id == m.ProductionAllocation.production_line_id
        ).where(m.ProductionLine.production_order_id != order_id)
    others = {line_id: quantity for line_id, quantity in s.execute(stmt)}
    # 同一张生产订单的几行可以分给同一批次明细（有特殊要求的单独成行，规则 8.4），合计后再比。
    own: Counter[int] = Counter()
    for line in lines:
        for a in line.allocations:
            own[a.order_delivery_line_id] += a.quantity
    for id, quantity in own.items():
        limit, other = targets[id].quantity, others.get(id, 0)
        if other + quantity > limit:
            raise violation(
                "batch_line_over_produced",
                f"订单批次明细 {id} 的数量为 {limit:.3f}，其他生产订单已分配 {other:.3f}，"
                f"这张再分配 {quantity:.3f} 就超过该行的数量",
            )


def _check_line_ids(current: ProductionOrderDetail, data: ProductionOrderUpdate) -> None:
    """修改时带 id 的明细必须是这张生产订单的，且不重复。"""
    known = {line.id for line in current.lines}
    for i, line in enumerate(data.lines):
        if line.id is not None and line.id not in known:
            raise ReferenceNotFound(("lines", i, "id"), "production_line", line.id)
    ids = (line.id for line in data.lines if line.id is not None)
    _check_no_repeats("生产明细 id", ids, "pk_production_line")


def _write_lines(
    s: Session,
    production_order_id: int,
    data: ProductionOrderCreate | ProductionOrderUpdate,
    flush: Callable[[], None],
) -> None:
    lines = _sync_children(
        s,
        m.ProductionLine.production_order_id,
        production_order_id,
        "id",
        [line.model_dump(exclude={"allocations"}) for line in data.lines],
        flush,
    )
    flush()  # 取得新明细的 id
    for obj, line in zip(lines, data.lines, strict=True):
        _sync_children(
            s,
            m.ProductionAllocation.production_line_id,
            obj.id,
            "order_delivery_line_id",
            [a.model_dump() for a in line.allocations],
            flush,
        )


def _lock_batch_lines(s: Session, order: ProductionOrderCreate | ProductionOrderDetail) -> None:
    """规则 8.13 的闸门：修改后分到的订单批次明细。"""
    ids = (a.order_delivery_line_id for line in order.lines for a in line.allocations)
    _lock_gates(s, m.OrderDeliveryLine, ids)


def create_production_order(
    s: Session, data: ProductionOrderCreate, *, today: date
) -> ProductionOrderDetail:
    _lock_batch_lines(s, data)
    _check_production_order(s, data, today)
    order = m.ProductionOrder(**data.model_dump(exclude={"lines"}))
    s.add(order)
    _flush(s)
    order_id = order.id
    _write_lines(s, order_id, data, lambda: _flush(s))
    _flush(s)
    return _reread(s, order_id, get_production_order)


def update_production_order(
    s: Session, id: int, data: ProductionOrderUpdate, *, today: date, expected_version: int | None
) -> ProductionOrderDetail:
    edit = _open(s, m.ProductionOrder, id, expected_version, get_production_order)
    current = get_production_order(s, id)
    if "lines" in data.model_fields_set:
        _check_line_ids(current, data)
    merged = _merged(current, data)
    _lock_batch_lines(s, merged)
    _check_production_order(s, merged, today, order_id=id)
    changes = _changes(data)
    changes.pop("lines", None)
    _apply(edit.root, changes)
    if "lines" in data.model_fields_set:
        _write_lines(s, id, data, edit.flush)
    edit.flush()
    return _reread(s, id, get_production_order)


def delete_production_order(s: Session, id: int, *, expected_version: int | None) -> None:
    _delete(s, m.ProductionOrder, id, expected_version, get_production_order)
