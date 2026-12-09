"""测试用的建行函数：每个函数写入一行合法数据并 flush，返回对象；关键字参数覆盖默认值。

约束测试在合法数据的基础上只改一处，断言被哪条约束拒绝。
"""

from datetime import date
from itertools import count

from sqlalchemy.orm import Session

from sales_ops.business import models as m

_seq = count(1)


def _add(s: Session, obj):
    s.add(obj)
    s.flush()
    return obj


def project(s: Session, **kw) -> m.Project:
    n = next(_seq)
    return _add(s, m.Project(**{"code": f"T-{n}", "name": f"测试项目 {n}", **kw}))


def customer(s: Session, **kw) -> m.Customer:
    return _add(s, m.Customer(**{"name": "Test Customer", "country": "PER", **kw}))


def product(s: Session, **kw) -> m.Product:
    n = next(_seq)
    return _add(
        s, m.Product(**{"model": f"M-{n}", "name": "测试产品", "product_type": "goods", **kw})
    )


# ---------- 合同层 ----------


def contract(s: Session, **kw) -> m.Contract:
    """一份合同及其第 1 版；版本挂在返回对象的 v1 属性上。"""
    if "project_id" not in kw:
        kw["project_id"] = project(s).id
    if "customer_id" not in kw:
        kw["customer_id"] = customer(s).id
    c = _add(s, m.Contract(**{"country": "PER", "currency": "USD", **kw}))
    c.v1 = contract_version(s, c, version_no=1)
    return c


def contract_version(s: Session, c: m.Contract, **kw) -> m.ContractVersion:
    return _add(s, m.ContractVersion(**{"contract_id": c.id, "version_no": next(_seq), **kw}))


def contract_change(s: Session, v: m.ContractVersion, **kw) -> m.ContractChange:
    defaults = {
        "contract_version_id": v.id,
        "table_name": "contract_item",
        "row_id": 1,
        "change_type": "modified",
        "before": {"quantity": "1"},
        "after": {"quantity": "2"},
    }
    return _add(s, m.ContractChange(**{**defaults, **kw}))


def contract_item(s: Session, c: m.Contract, **kw) -> m.ContractItem:
    if "product_id" not in kw:
        kw["product_id"] = product(s).id
    defaults = {
        "contract_id": c.id,
        "version_id": c.v1.id,
        "line_no": next(_seq),
        "description": "测试明细",
        "quantity": 10,
        "unit_price": 5,
        "amount": 50,
    }
    return _add(s, m.ContractItem(**{**defaults, **kw}))


def contract_delivery(s: Session, c: m.Contract, **kw) -> m.ContractDelivery:
    defaults = {"contract_id": c.id, "version_id": c.v1.id, "batch_no": next(_seq)}
    return _add(s, m.ContractDelivery(**{**defaults, **kw}))


def contract_delivery_line(
    s: Session, c: m.Contract, d: m.ContractDelivery, i: m.ContractItem, **kw
) -> m.ContractDeliveryLine:
    defaults = {
        "contract_id": c.id,
        "contract_delivery_id": d.id,
        "contract_item_id": i.id,
        "quantity": 10,
    }
    return _add(s, m.ContractDeliveryLine(**{**defaults, **kw}))


def contract_payment_term(s: Session, c: m.Contract, **kw) -> m.ContractPaymentTerm:
    defaults = {
        "contract_id": c.id,
        "version_id": c.v1.id,
        "seq": next(_seq),
        "payment_type": "advance",
        "applies_to": "each_order",
        "amount_method": "percent",
        "percent": 30,
    }
    return _add(s, m.ContractPaymentTerm(**{**defaults, **kw}))


# ---------- 订单层 ----------


def order(s: Session, **kw) -> m.CustomerOrder:
    """一张客户订单及其第 1 版；版本挂在返回对象的 v1 属性上。"""
    if "project_id" not in kw:
        kw["project_id"] = project(s).id
    if "customer_id" not in kw:
        kw["customer_id"] = customer(s).id
    defaults = {"kind": "customer", "country": "PER", "currency": "USD", "total_amount": 100}
    o = _add(s, m.CustomerOrder(**{**defaults, **kw}))
    o.v1 = order_version(s, o, version_no=1)
    return o


def order_version(s: Session, o: m.CustomerOrder, **kw) -> m.OrderVersion:
    return _add(s, m.OrderVersion(**{"order_id": o.id, "version_no": next(_seq), **kw}))


def order_change(s: Session, v: m.OrderVersion, **kw) -> m.OrderChange:
    defaults = {
        "order_version_id": v.id,
        "table_name": "order_item",
        "row_id": 1,
        "change_type": "modified",
        "before": {"quantity": "1"},
        "after": {"quantity": "2"},
    }
    return _add(s, m.OrderChange(**{**defaults, **kw}))


def order_item(s: Session, o: m.CustomerOrder, **kw) -> m.OrderItem:
    if "product_id" not in kw:
        kw["product_id"] = product(s).id
    defaults = {
        "order_id": o.id,
        "version_id": o.v1.id,
        "line_no": next(_seq),
        "description": "测试明细",
        "quantity": 10,
        "unit_price": 5,
        "amount": 50,
        "source": "order",
    }
    return _add(s, m.OrderItem(**{**defaults, **kw}))


def order_delivery(s: Session, o: m.CustomerOrder, **kw) -> m.OrderDelivery:
    defaults = {"order_id": o.id, "version_id": o.v1.id, "batch_no": next(_seq), "source": "order"}
    return _add(s, m.OrderDelivery(**{**defaults, **kw}))


def order_delivery_line(
    s: Session, o: m.CustomerOrder, d: m.OrderDelivery, i: m.OrderItem, **kw
) -> m.OrderDeliveryLine:
    defaults = {"order_id": o.id, "order_delivery_id": d.id, "order_item_id": i.id, "quantity": 10}
    return _add(s, m.OrderDeliveryLine(**{**defaults, **kw}))


def order_payment_node(s: Session, o: m.CustomerOrder, **kw) -> m.OrderPaymentNode:
    defaults = {
        "order_id": o.id,
        "version_id": o.v1.id,
        "seq": next(_seq),
        "payment_type": "advance",
        "amount": 30,
        "source": "order",
    }
    return _add(s, m.OrderPaymentNode(**{**defaults, **kw}))


# ---------- 事实：生产 ----------


def batch_line(s: Session, **kw) -> m.OrderDeliveryLine:
    """一张新订单上的一行批次明细（订单、明细、批次一并建好），供事实表引用。"""
    o = order(s, **kw)
    return order_delivery_line(s, o, order_delivery(s, o), order_item(s, o))


def production_order(s: Session, **kw) -> m.ProductionOrder:
    if "project_id" not in kw:
        kw["project_id"] = project(s).id
    n = next(_seq)
    defaults = {"production_no": f"PRD-{n}", "issued_on": date(2026, 3, 1)}
    return _add(s, m.ProductionOrder(**{**defaults, **kw}))


def production_line(s: Session, po: m.ProductionOrder, **kw) -> m.ProductionLine:
    if "product_id" not in kw:
        kw["product_id"] = product(s).id
    return _add(s, m.ProductionLine(**{"production_order_id": po.id, "quantity": 10, **kw}))


def production_allocation(
    s: Session, line: m.ProductionLine, odl: m.OrderDeliveryLine, **kw
) -> m.ProductionAllocation:
    defaults = {"production_line_id": line.id, "order_delivery_line_id": odl.id, "quantity": 10}
    return _add(s, m.ProductionAllocation(**{**defaults, **kw}))


# ---------- 事实：出运与交付 ----------


def shipment(s: Session, **kw) -> m.Shipment:
    if "project_id" not in kw:
        kw["project_id"] = project(s).id
    return _add(s, m.Shipment(**{"shipment_no": f"SHP-{next(_seq)}", **kw}))


def shipment_batch(s: Session, sh: m.Shipment, d: m.OrderDelivery, **kw) -> m.ShipmentBatch:
    return _add(s, m.ShipmentBatch(**{"shipment_id": sh.id, "order_delivery_id": d.id, **kw}))


def delivery_event(s: Session, d: m.OrderDelivery, **kw) -> m.DeliveryEvent:
    defaults = {
        "order_delivery_id": d.id,
        "event_type": "accepted",
        "occurred_on": date(2026, 6, 1),
    }
    return _add(s, m.DeliveryEvent(**{**defaults, **kw}))


# ---------- 事实：收款 ----------


def payment_request(s: Session, node: m.OrderPaymentNode, **kw) -> m.PaymentRequest:
    defaults = {"order_payment_node_id": node.id, "requested_on": date(2026, 3, 1)}
    return _add(s, m.PaymentRequest(**{**defaults, **kw}))


def payment_receipt(s: Session, **kw) -> m.PaymentReceipt:
    if "customer_id" not in kw:
        kw["customer_id"] = customer(s).id
    defaults = {"received_on": date(2026, 3, 10), "currency": "USD", "amount": 30}
    return _add(s, m.PaymentReceipt(**{**defaults, **kw}))


def receipt_allocation(
    s: Session, r: m.PaymentReceipt, node: m.OrderPaymentNode, **kw
) -> m.ReceiptAllocation:
    defaults = {"receipt_id": r.id, "order_payment_node_id": node.id, "amount": 30}
    return _add(s, m.ReceiptAllocation(**{**defaults, **kw}))
