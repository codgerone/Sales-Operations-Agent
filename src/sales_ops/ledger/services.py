"""业务台账的写入：主数据与事实的新建、修改、删除，以及写入时的规则检查。

约定（docs/changes/v1.3.md "事务"）：
- 服务函数只 flush，不提交：事务边界由调用方决定（HTTP 接口一个请求一个事务；以后的导入流程
  可以把多次写入放进一个事务）。
- 输入是 schemas 中的写入模型，输出是输出模型；错误是 ledger.errors 中的异常，不是 HTTP 异常。
- 引用的记录不存在时先查出并抛 ReferenceNotFound，指出是输入中的哪个字段；数据库约束是最后一道防线，
  flush 时的约束错误转换成 Duplicate / StillReferenced / ConstraintViolation。
- 事实的规则检查（_check_xxx）在写入之前进行，对象是写入后的完整状态：新建时就是输入，修改时是
  现有记录合并输入（_merged）。新建与修改因此共用同一份检查；被拒绝时会话里没有任何改动。
- 一次违反多条规则时返回第一条：先查输入自身（至少一条子记录、重复、实际日期），再查与别的记录的关系。
"""

from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m
from sales_ops.ledger.errors import (
    DUPLICATE_MESSAGES,
    Duplicate,
    ReferenceNotFound,
    from_integrity_error,
    violation,
)
from sales_ops.ledger.queries import (
    get_delivery_event,
    get_existing,
    get_payment_request,
    get_receipt,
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
    ProductOut,
    ProductUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    ReceiptCreate,
    ReceiptDetail,
    ReceiptUpdate,
)

# ---------- 通用 ----------


def _flush(s: Session, *, deleting: bool = False) -> None:
    try:
        s.flush()
    except IntegrityError as exc:
        raise from_integrity_error(exc, deleting=deleting) from exc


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


def _delete(s: Session, model: type, id: int) -> None:
    """删除一行：子记录随之删除（CASCADE）；仍被别处引用时抛 StillReferenced。"""
    s.delete(get_existing(s, model, id))
    _flush(s, deleting=True)


# ---------- 事实：通用 ----------


def _merged(current: Any, data: BaseModel) -> Any:
    """修改后的完整状态：现有记录的详情，换上客户端传了的字段。只供检查使用，不写入。"""
    return current.model_copy(update={f: getattr(data, f) for f in data.model_fields_set})


def _sync_children(
    s: Session, model: type, parent_col: Any, parent_id: int, key: str, rows: list[dict[str, Any]]
) -> list[Any]:
    """子记录整体替换：按 key 对上的原行原地更新（id 不变），新的插入，没出现的删除。

    新建时没有原行，全部插入。rows 中的 key 不重复，由调用方先检查。返回的对象与 rows 顺序一致。
    """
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
    for obj in existing.values():
        s.delete(obj)
    return result


def _finish(s: Session) -> None:
    """写入并让会话中的对象失效：返回值从数据库重新读取，数值精度与之后的查询一致。"""
    _flush(s)
    s.expire_all()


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


def update_project(s: Session, id: int, data: ProjectUpdate) -> ProjectOut:
    project = get_existing(s, m.Project, id)
    _apply(project, _changes(data))
    _flush(s)
    return ProjectOut.model_validate(project)


def delete_project(s: Session, id: int) -> None:
    _delete(s, m.Project, id)


# ---------- 客户 ----------


def create_customer(s: Session, data: CustomerCreate) -> CustomerOut:
    _require(s, m.Country, data.country, ("country",))
    customer = m.Customer(**data.model_dump())
    s.add(customer)
    _flush(s)
    return CustomerOut.model_validate(customer)


def update_customer(s: Session, id: int, data: CustomerUpdate) -> CustomerOut:
    customer = get_existing(s, m.Customer, id)
    changes = _changes(data)
    if "country" in changes:
        _require(s, m.Country, changes["country"], ("country",))
    _apply(customer, changes)
    _flush(s)
    return CustomerOut.model_validate(customer)


def delete_customer(s: Session, id: int) -> None:
    _delete(s, m.Customer, id)


# ---------- 产品 ----------


def create_product(s: Session, data: ProductCreate) -> ProductOut:
    product = m.Product(**data.model_dump())
    s.add(product)
    _flush(s)
    return ProductOut.model_validate(product)


def update_product(s: Session, id: int, data: ProductUpdate) -> ProductOut:
    product = get_existing(s, m.Product, id)
    _apply(product, _changes(data))
    _flush(s)
    return ProductOut.model_validate(product)


def delete_product(s: Session, id: int) -> None:
    _delete(s, m.Product, id)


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


def _write_allocations(s: Session, receipt_id: int, data: ReceiptCreate | ReceiptUpdate) -> None:
    _sync_children(
        s,
        m.ReceiptAllocation,
        m.ReceiptAllocation.receipt_id,
        receipt_id,
        "order_payment_node_id",
        [a.model_dump() for a in data.allocations],
    )


def create_receipt(s: Session, data: ReceiptCreate, *, today: date) -> ReceiptDetail:
    _check_receipt(s, data, today)
    receipt = m.PaymentReceipt(**data.model_dump(exclude={"allocations"}))
    s.add(receipt)
    _flush(s)
    receipt_id = receipt.id
    _write_allocations(s, receipt_id, data)
    _finish(s)
    return get_receipt(s, receipt_id)


def update_receipt(s: Session, id: int, data: ReceiptUpdate, *, today: date) -> ReceiptDetail:
    _check_receipt(s, _merged(get_receipt(s, id), data), today, receipt_id=id)
    changes = _changes(data)
    changes.pop("allocations", None)
    _apply(get_existing(s, m.PaymentReceipt, id), changes)
    if "allocations" in data.model_fields_set:
        _write_allocations(s, id, data)
    _finish(s)
    return get_receipt(s, id)


def delete_receipt(s: Session, id: int) -> None:
    _delete(s, m.PaymentReceipt, id)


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
    s: Session, id: int, data: PaymentRequestUpdate, *, today: date
) -> PaymentRequestOut:
    _check_actual_dates(today, [("请款日", _merged(get_payment_request(s, id), data).requested_on)])
    request = get_existing(s, m.PaymentRequest, id)
    _apply(request, _changes(data))
    _flush(s)
    return PaymentRequestOut.model_validate(request)


def delete_payment_request(s: Session, id: int) -> None:
    _delete(s, m.PaymentRequest, id)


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
        for e in s.scalars(select(m.DeliveryEvent).filter_by(order_delivery_id=batch_id))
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
        .where(m.ShipmentBatch.order_delivery_id == batch_id)
    ).one_or_none()
    if shipped is not None:
        steps |= _shipment_steps(*shipped)
    _check_delivery_steps(batch_id, steps)


def create_delivery_event(
    s: Session, data: DeliveryEventCreate, *, today: date
) -> DeliveryEventOut:
    _check_delivery_event(s, data, today)
    event = m.DeliveryEvent(**data.model_dump())
    s.add(event)
    _flush(s)
    return DeliveryEventOut.model_validate(event)


def update_delivery_event(
    s: Session, id: int, data: DeliveryEventUpdate, *, today: date
) -> DeliveryEventOut:
    _check_delivery_event(s, _merged(get_delivery_event(s, id), data), today, event_id=id)
    event = get_existing(s, m.DeliveryEvent, id)
    _apply(event, _changes(data))
    _flush(s)
    return DeliveryEventOut.model_validate(event)


def delete_delivery_event(s: Session, id: int) -> None:
    _delete(s, m.DeliveryEvent, id)
