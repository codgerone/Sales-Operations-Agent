"""业务台账的只读查询：列表、详情、项目全貌。返回 schemas 中的输出模型，不修改数据。

详情按层批量查询：每一层一条 `WHERE 父 id IN (...)`，查询次数固定，不随行数增长
（逐行再查子记录是 N+1 问题）。模型之间没有 relationship，子记录在这里按父 id 分组后嵌套。
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import tzinfo
from decimal import Decimal
from typing import Any, TypeVar

from sqlalchemy import Select, func, inspect, or_, select
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m
from sales_ops.ledger.errors import NotFound
from sales_ops.ledger.schemas import (
    AuditOperationOut,
    ContractDetail,
    CountryOut,
    CurrencyOut,
    CustomerOut,
    DeliveryEventOut,
    OrderDetail,
    OutModel,
    Page,
    PaymentRequestOut,
    ProductionOrderDetail,
    ProductOut,
    ProjectDetail,
    ProjectOut,
    ReceiptDetail,
    ShipmentDetail,
)

O = TypeVar("O", bound=OutModel)


def _page_rows(s: Session, stmt: Select, *, limit: int, offset: int) -> tuple[list[Any], int]:
    """本页的行与总行数。stmt 已带过滤与排序；总行数是过滤后的。"""
    total = s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    return list(s.scalars(stmt.limit(limit).offset(offset))), total


def _page(s: Session, stmt: Select, out: type[O], *, limit: int, offset: int) -> Page[O]:
    rows, total = _page_rows(s, stmt, limit=limit, offset=offset)
    return Page[out](items=[out.model_validate(r) for r in rows], total=total)


def _contains(q: str, *columns: Any) -> Any:
    """任一列包含 q（不区分大小写；q 中的 % 与 _ 按字面匹配）。"""
    return or_(*(c.icontains(q, autoescape=True) for c in columns))


def get_existing(s: Session, model: type, id: Any) -> Any:
    """按主键取一行；不存在时抛 NotFound。"""
    obj = s.get(model, id)
    if obj is None:
        raise NotFound(model.__tablename__, id)
    return obj


# ---------- 代码表 ----------


def list_countries(s: Session, *, q: str | None, limit: int, offset: int) -> Page[CountryOut]:
    stmt = select(m.Country).order_by(m.Country.code)
    if q:
        stmt = stmt.where(_contains(q, m.Country.code, m.Country.name_zh, m.Country.name_en))
    return _page(s, stmt, CountryOut, limit=limit, offset=offset)


def list_currencies(s: Session, *, q: str | None, limit: int, offset: int) -> Page[CurrencyOut]:
    stmt = select(m.Currency).order_by(m.Currency.code)
    if q:
        stmt = stmt.where(_contains(q, m.Currency.code, m.Currency.name_zh))
    return _page(s, stmt, CurrencyOut, limit=limit, offset=offset)


# ---------- 主数据 ----------


def list_projects(s: Session, *, q: str | None, limit: int, offset: int) -> Page[ProjectOut]:
    stmt = select(m.Project).order_by(m.Project.id)
    if q:
        stmt = stmt.where(_contains(q, m.Project.code, m.Project.name))
    return _page(s, stmt, ProjectOut, limit=limit, offset=offset)


def get_project_summary(s: Session, id: int) -> ProjectOut:
    """项目自身的字段，不含合同、订单与事实（全貌见 get_project）。"""
    return ProjectOut.model_validate(get_existing(s, m.Project, id))


def list_customers(
    s: Session, *, q: str | None, country: str | None, limit: int, offset: int
) -> Page[CustomerOut]:
    stmt = select(m.Customer).order_by(m.Customer.id)
    if q:
        stmt = stmt.where(_contains(q, m.Customer.name))
    if country:
        stmt = stmt.where(m.Customer.country == country)
    return _page(s, stmt, CustomerOut, limit=limit, offset=offset)


def get_customer(s: Session, id: int) -> CustomerOut:
    return CustomerOut.model_validate(get_existing(s, m.Customer, id))


def list_products(
    s: Session, *, q: str | None, product_type: str | None, limit: int, offset: int
) -> Page[ProductOut]:
    stmt = select(m.Product).order_by(m.Product.id)
    if q:
        stmt = stmt.where(_contains(q, m.Product.model, m.Product.name))
    if product_type:
        stmt = stmt.where(m.Product.product_type == product_type)
    return _page(s, stmt, ProductOut, limit=limit, offset=offset)


def get_product(s: Session, id: int) -> ProductOut:
    return ProductOut.model_validate(get_existing(s, m.Product, id))


# ---------- 详情：按层批量查询 ----------


def _cols(obj: Any) -> dict[str, Any]:
    """一行的全部列，作为输出模型的输入（输出模型忽略不对外的列）。"""
    return {a.key: getattr(obj, a.key) for a in inspect(obj).mapper.column_attrs}


def _children(
    s: Session, model: type, parent_col: Any, parent_ids: Iterable[int], *order_by: Any
) -> defaultdict[int, list[Any]]:
    """子记录按父 id 分组。parent_ids 为空时同样执行一次查询，查询次数固定。"""
    groups: defaultdict[int, list[Any]] = defaultdict(list)
    stmt = select(model).where(parent_col.in_(list(parent_ids))).order_by(*order_by, model.id)
    for row in s.scalars(stmt):
        groups[getattr(row, parent_col.key)].append(row)
    return groups


def _customer_refs(s: Session, ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    rows = s.execute(select(m.Customer.id, m.Customer.name).where(m.Customer.id.in_(list(ids))))
    return {r.id: {"id": r.id, "name": r.name} for r in rows}


def _contract_details(s: Session, contracts: list[m.Contract]) -> list[ContractDetail]:
    ids = [c.id for c in contracts]
    customers = _customer_refs(s, {c.customer_id for c in contracts})
    items = _children(s, m.ContractItem, m.ContractItem.contract_id, ids, m.ContractItem.line_no)
    deliveries = _children(
        s, m.ContractDelivery, m.ContractDelivery.contract_id, ids, m.ContractDelivery.batch_no
    )
    delivery_ids = [d.id for group in deliveries.values() for d in group]
    lines = _children(
        s, m.ContractDeliveryLine, m.ContractDeliveryLine.contract_delivery_id, delivery_ids
    )
    terms = _children(
        s, m.ContractPaymentTerm, m.ContractPaymentTerm.contract_id, ids, m.ContractPaymentTerm.seq
    )
    versions = _children(
        s, m.ContractVersion, m.ContractVersion.contract_id, ids, m.ContractVersion.version_no
    )
    version_ids = [v.id for group in versions.values() for v in group]
    changes = _children(s, m.ContractChange, m.ContractChange.contract_version_id, version_ids)

    return [
        ContractDetail.model_validate(
            {
                **_cols(c),
                "customer": customers[c.customer_id],
                "items": [_cols(i) for i in items[c.id]],
                "deliveries": [
                    {**_cols(d), "lines": [_cols(x) for x in lines[d.id]]} for d in deliveries[c.id]
                ],
                "payment_terms": [_cols(t) for t in terms[c.id]],
                "versions": [
                    {**_cols(v), "changes": [_cols(x) for x in changes[v.id]]}
                    for v in versions[c.id]
                ],
            }
        )
        for c in contracts
    ]


def _order_details(s: Session, orders: list[m.CustomerOrder]) -> list[OrderDetail]:
    ids = [o.id for o in orders]
    customers = _customer_refs(s, {o.customer_id for o in orders})
    items = _children(s, m.OrderItem, m.OrderItem.order_id, ids, m.OrderItem.line_no)
    deliveries = _children(
        s, m.OrderDelivery, m.OrderDelivery.order_id, ids, m.OrderDelivery.batch_no
    )
    delivery_ids = [d.id for group in deliveries.values() for d in group]
    lines = _children(s, m.OrderDeliveryLine, m.OrderDeliveryLine.order_delivery_id, delivery_ids)
    events = _children(
        s,
        m.DeliveryEvent,
        m.DeliveryEvent.order_delivery_id,
        delivery_ids,
        m.DeliveryEvent.occurred_on,
    )
    shipments = {
        r.order_delivery_id: {"id": r.id, "shipment_no": r.shipment_no}
        for r in s.execute(
            select(m.ShipmentBatch.order_delivery_id, m.Shipment.id, m.Shipment.shipment_no)
            .join(m.Shipment, m.Shipment.id == m.ShipmentBatch.shipment_id)
            .where(m.ShipmentBatch.order_delivery_id.in_(delivery_ids))
        )
    }
    nodes = _children(
        s, m.OrderPaymentNode, m.OrderPaymentNode.order_id, ids, m.OrderPaymentNode.seq
    )
    node_ids = [n.id for group in nodes.values() for n in group]
    requests = _children(
        s,
        m.PaymentRequest,
        m.PaymentRequest.order_payment_node_id,
        node_ids,
        m.PaymentRequest.requested_on,
    )
    allocations: defaultdict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in s.execute(
        select(
            m.ReceiptAllocation.order_payment_node_id,
            m.ReceiptAllocation.receipt_id,
            m.PaymentReceipt.received_on,
            m.ReceiptAllocation.amount,
        )
        .join(m.PaymentReceipt, m.PaymentReceipt.id == m.ReceiptAllocation.receipt_id)
        .where(m.ReceiptAllocation.order_payment_node_id.in_(node_ids))
        .order_by(m.PaymentReceipt.received_on, m.ReceiptAllocation.receipt_id)
    ):
        allocations[r.order_payment_node_id].append(
            {"receipt_id": r.receipt_id, "received_on": r.received_on, "amount": r.amount}
        )
    versions = _children(s, m.OrderVersion, m.OrderVersion.order_id, ids, m.OrderVersion.version_no)
    version_ids = [v.id for group in versions.values() for v in group]
    changes = _children(s, m.OrderChange, m.OrderChange.order_version_id, version_ids)

    def node(n: m.OrderPaymentNode) -> dict[str, Any]:
        received = sum((a["amount"] for a in allocations[n.id]), Decimal("0.00"))
        return {
            **_cols(n),
            "payment_requests": [_cols(r) for r in requests[n.id]],
            "allocations": allocations[n.id],
            "receivable": n.amount,
            "received": received,
            "outstanding": n.amount - received,
        }

    return [
        OrderDetail.model_validate(
            {
                **_cols(o),
                "customer": customers[o.customer_id],
                "items": [_cols(i) for i in items[o.id]],
                "deliveries": [
                    {
                        **_cols(d),
                        "lines": [_cols(x) for x in lines[d.id]],
                        "shipment": shipments.get(d.id),
                        "delivery_events": [_cols(e) for e in events[d.id]],
                    }
                    for d in deliveries[o.id]
                ],
                "payment_nodes": [node(n) for n in nodes[o.id]],
                "versions": [
                    {**_cols(v), "changes": [_cols(x) for x in changes[v.id]]}
                    for v in versions[o.id]
                ],
            }
        )
        for o in orders
    ]


def _production_details(
    s: Session, production_orders: list[m.ProductionOrder]
) -> list[ProductionOrderDetail]:
    ids = [p.id for p in production_orders]
    lines = _children(s, m.ProductionLine, m.ProductionLine.production_order_id, ids)
    line_ids = [x.id for group in lines.values() for x in group]
    allocations = _children(
        s, m.ProductionAllocation, m.ProductionAllocation.production_line_id, line_ids
    )
    return [
        ProductionOrderDetail.model_validate(
            {
                **_cols(p),
                "lines": [
                    {**_cols(x), "allocations": [_cols(a) for a in allocations[x.id]]}
                    for x in lines[p.id]
                ],
            }
        )
        for p in production_orders
    ]


def _shipment_details(s: Session, shipments: list[m.Shipment]) -> list[ShipmentDetail]:
    batches = _children(s, m.ShipmentBatch, m.ShipmentBatch.shipment_id, [x.id for x in shipments])
    return [
        ShipmentDetail.model_validate({**_cols(x), "batches": [_cols(b) for b in batches[x.id]]})
        for x in shipments
    ]


def _receipt_details(s: Session, receipts: list[m.PaymentReceipt]) -> list[ReceiptDetail]:
    allocations = _children(
        s, m.ReceiptAllocation, m.ReceiptAllocation.receipt_id, [r.id for r in receipts]
    )
    return [
        ReceiptDetail.model_validate(
            {**_cols(r), "allocations": [_cols(a) for a in allocations[r.id]]}
        )
        for r in receipts
    ]


def get_contract(s: Session, id: int) -> ContractDetail:
    return _contract_details(s, [get_existing(s, m.Contract, id)])[0]


def get_order(s: Session, id: int) -> OrderDetail:
    return _order_details(s, [get_existing(s, m.CustomerOrder, id)])[0]


def get_production_order(s: Session, id: int) -> ProductionOrderDetail:
    return _production_details(s, [get_existing(s, m.ProductionOrder, id)])[0]


def get_shipment(s: Session, id: int) -> ShipmentDetail:
    return _shipment_details(s, [get_existing(s, m.Shipment, id)])[0]


def get_payment_request(s: Session, id: int) -> PaymentRequestOut:
    return PaymentRequestOut.model_validate(get_existing(s, m.PaymentRequest, id))


def get_delivery_event(s: Session, id: int) -> DeliveryEventOut:
    return DeliveryEventOut.model_validate(get_existing(s, m.DeliveryEvent, id))


def get_receipt(s: Session, id: int) -> ReceiptDetail:
    return _receipt_details(s, [get_existing(s, m.PaymentReceipt, id)])[0]


def list_receipts(
    s: Session, *, customer_id: int | None, limit: int, offset: int
) -> Page[ReceiptDetail]:
    stmt = select(m.PaymentReceipt).order_by(m.PaymentReceipt.received_on, m.PaymentReceipt.id)
    if customer_id is not None:
        stmt = stmt.where(m.PaymentReceipt.customer_id == customer_id)
    rows, total = _page_rows(s, stmt, limit=limit, offset=offset)
    return Page[ReceiptDetail](items=_receipt_details(s, rows), total=total)


def get_project(s: Session, id: int) -> ProjectDetail:
    """项目全貌：合同、订单（含付款节点的应收、已收、未收）、生产订单、出运。"""
    project = get_existing(s, m.Project, id)

    def rows(model: type) -> list[Any]:
        return list(s.scalars(select(model).where(model.project_id == id).order_by(model.id)))

    return ProjectDetail.model_validate(
        {
            **_cols(project),
            "contracts": _contract_details(s, rows(m.Contract)),
            "orders": _order_details(s, rows(m.CustomerOrder)),
            "production_orders": _production_details(s, rows(m.ProductionOrder)),
            "shipments": _shipment_details(s, rows(m.Shipment)),
        }
    )


# ---------- 审计 ----------


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """改了哪些字段。两边都是同一次写入时的整行，列相同。"""
    return {k: {"before": before[k], "after": after[k]} for k in after if before[k] != after[k]}


def list_audit_operations(
    s: Session, *, record: tuple[str, int] | None, timezone: tzinfo, limit: int, offset: int
) -> Page[AuditOperationOut]:
    """审计操作，最近的在前；每个操作带它的全部记录变化。

    record 为（聚合根的表名, id）时只列涉及它的操作。只改了子记录的操作也在其中：根的版本号会加 1，
    所以根必有变化。记录已删除时照样查得到；没有历史时返回空列表。

    按 id 而不是时刻排序：时刻是事务开始的时刻，等过锁的操作开始得早、写入得晚。
    """
    stmt = select(m.AuditOperation).order_by(m.AuditOperation.id.desc())
    if record is not None:
        table, row_id = record
        involved = select(m.AuditChange.operation_id).filter_by(table_name=table, row_id=row_id)
        stmt = stmt.where(m.AuditOperation.id.in_(involved))
    operations, total = _page_rows(s, stmt, limit=limit, offset=offset)
    changes = _children(s, m.AuditChange, m.AuditChange.operation_id, [op.id for op in operations])
    items = [
        AuditOperationOut.model_validate(
            {
                **_cols(op),
                "recorded_at": op.created_at.astimezone(timezone),
                "changes": [
                    {
                        **_cols(c),
                        "changed": _changed_fields(c.before, c.after)
                        if c.before is not None and c.after is not None
                        else None,
                    }
                    for c in changes[op.id]
                ],
            }
        )
        for op in operations
    ]
    return Page[AuditOperationOut](items=items, total=total)
