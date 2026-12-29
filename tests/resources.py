"""可以修改的 8 类资源，各一份样例：登记、修改的请求体。版本检查与审计的测试按它逐类执行。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import builders as b
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Sample:
    path: str  # 接口地址
    table: str  # 聚合根的表名
    create: dict[str, Any]
    change: dict[str, Any]  # 只改根的一个字段
    children: dict[str, int]  # 登记时写入的子记录：表名 → 行数


def _project(s: Session) -> Sample:
    return Sample("/projects", "project", {"code": "V-1", "name": "旧"}, {"name": "新"}, {})


def _customer(s: Session) -> Sample:
    create = {"name": "旧", "country": "PER"}
    return Sample("/customers", "customer", create, {"name": "新"}, {})


def _product(s: Session) -> Sample:
    create = {"model": "V-1", "name": "旧", "product_type": "goods"}
    return Sample("/products", "product", create, {"name": "新"}, {})


def _receipt(s: Session) -> Sample:
    o = b.order(s)
    nodes = [b.order_payment_node(s, o, amount=100).id for _ in range(2)]
    create = {
        "customer_id": o.customer_id,
        "received_on": "2026-05-01",
        "currency": "USD",
        "amount": "30",
        "allocations": [
            {"order_payment_node_id": nodes[0], "amount": "10"},
            {"order_payment_node_id": nodes[1], "amount": "20"},
        ],
    }
    children = {"receipt_allocation": 2}
    return Sample("/receipts", "payment_receipt", create, {"bank_ref": "新"}, children)


def _payment_request(s: Session) -> Sample:
    node = b.order_payment_node(s, b.order(s))
    create = {"order_payment_node_id": node.id, "requested_on": "2026-05-01"}
    return Sample("/payment-requests", "payment_request", create, {"invoice_no": "新"}, {})


def _delivery_event(s: Session) -> Sample:
    d = b.order_delivery(s, b.order(s))
    create = {"order_delivery_id": d.id, "event_type": "accepted", "occurred_on": "2026-05-01"}
    return Sample("/delivery-events", "delivery_event", create, {"note": "新"}, {})


def _shipment(s: Session) -> Sample:
    o = b.order(s)
    batches = [{"order_delivery_id": b.order_delivery(s, o).id} for _ in range(2)]
    create = {"project_id": o.project_id, "shipment_no": "V-1", "batches": batches}
    return Sample("/shipments", "shipment", create, {"bl_no": "新"}, {"shipment_batch": 2})


def _production_order(s: Session) -> Sample:
    o = b.order(s)
    item = b.order_item(s, o)
    targets = [b.order_delivery_line(s, o, b.order_delivery(s, o), item).id for _ in range(3)]

    def line(*ids: int) -> dict[str, Any]:
        return {
            "product_id": item.product_id,
            "quantity": str(2 * len(ids)),
            "allocations": [{"order_delivery_line_id": i, "quantity": "2"} for i in ids],
        }

    create = {
        "project_id": o.project_id,
        "production_no": "V-1",
        "issued_on": "2026-03-01",
        "lines": [line(*targets[:2]), line(targets[2])],
    }
    children = {"production_line": 2, "production_allocation": 3}
    change = {"completed_on": "2026-04-01"}
    return Sample("/production-orders", "production_order", create, change, children)


SAMPLES: dict[str, Callable[[Session], Sample]] = {
    "project": _project,
    "customer": _customer,
    "product": _product,
    "payment_receipt": _receipt,
    "payment_request": _payment_request,
    "delivery_event": _delivery_event,
    "shipment": _shipment,
    "production_order": _production_order,
}
