"""事实表（第 2 步）的约束：每条一个用例，在合法数据上只改一处，断言错误中出现那条约束的名字。

约束清单见提案 docs/archive/changes/v1.2.md 第 2 步"数据库约束"。
"""

from datetime import date

import builders as b
import pytest
from sqlalchemy.exc import IntegrityError


def case(constraint: str, violate, note: str = ""):
    return pytest.param(constraint, violate, id=f"{constraint}-{note}" if note else constraint)


# ---------- 生产 ----------


def _dup_production_no(s):
    b.production_order(s, production_no="PRD-DUP")
    b.production_order(s, production_no="PRD-DUP")


def _production_order(**kw):
    return lambda s: b.production_order(s, **kw)


def _production_line(**kw):
    return lambda s: b.production_line(s, b.production_order(s), **kw)


def _production_allocation(**kw):
    def violate(s):
        line = b.production_line(s, b.production_order(s))
        b.production_allocation(s, line, b.batch_line(s), **kw)

    return violate


def _dup_production_allocation(s):
    line = b.production_line(s, b.production_order(s))
    odl = b.batch_line(s)
    b.production_allocation(s, line, odl, quantity=4)
    b.production_allocation(s, line, odl, quantity=6)


# ---------- 出运与交付 ----------


def _batch(s):
    o = b.order(s)
    return b.order_delivery(s, o)


def _dup_shipment_no(s):
    b.shipment(s, shipment_no="SHP-DUP")
    b.shipment(s, shipment_no="SHP-DUP")


def _batch_in_second_shipment(s):
    """同一批进入第二次出运（规则 8.2）。"""
    d = _batch(s)
    b.shipment_batch(s, b.shipment(s), d)
    b.shipment_batch(s, b.shipment(s), d)


def _second_acceptance(s):
    """同一批第二次验收（规则 8.6）。"""
    d = _batch(s)
    b.delivery_event(s, d, event_type="accepted", occurred_on=date(2026, 6, 1))
    b.delivery_event(s, d, event_type="accepted", occurred_on=date(2026, 7, 1))


# ---------- 收款 ----------


def _node(s):
    return b.order_payment_node(s, b.order(s))


def _receipt_allocation(**kw):
    return lambda s: b.receipt_allocation(s, b.payment_receipt(s), _node(s), **kw)


def _dup_receipt_allocation(s):
    r, node = b.payment_receipt(s, amount=30), _node(s)
    b.receipt_allocation(s, r, node, amount=10)
    b.receipt_allocation(s, r, node, amount=20)


CASES = [
    # ---------- 生产 ----------
    case("uq_production_order_production_no", _dup_production_no),
    case("ck_production_order_production_no_not_blank", _production_order(production_no=" ")),
    case(
        "ck_production_order_completed_after_issued",
        _production_order(issued_on=date(2026, 3, 1), completed_on=date(2026, 2, 1)),
    ),
    case("ck_production_line_quantity_positive", _production_line(quantity=0)),
    case("ck_production_allocation_quantity_positive", _production_allocation(quantity=-1)),
    case("uq_production_allocation_line_pair", _dup_production_allocation),
    # ---------- 出运与交付 ----------
    case("uq_shipment_shipment_no", _dup_shipment_no),
    case("ck_shipment_shipment_no_not_blank", lambda s: b.shipment(s, shipment_no="")),
    case(
        "ck_shipment_arrived_after_shipped",
        lambda s: b.shipment(s, shipped_on=date(2026, 5, 10), arrived_on=date(2026, 5, 1)),
    ),
    case("uq_shipment_batch_order_delivery_id", _batch_in_second_shipment),
    case("uq_delivery_event_order_delivery_id_event_type", _second_acceptance),
    case(
        "ck_delivery_event_event_type_enum",
        lambda s: b.delivery_event(s, _batch(s), event_type="shipped"),
    ),
    # ---------- 收款 ----------
    case("ck_payment_receipt_amount_positive", lambda s: b.payment_receipt(s, amount=0)),
    case("fk_payment_receipt_currency_currency", lambda s: b.payment_receipt(s, currency="XXY")),
    case("ck_receipt_allocation_amount_positive", _receipt_allocation(amount=-5)),
    case("uq_receipt_allocation_receipt_id_order_payment_node_id", _dup_receipt_allocation),
]


@pytest.mark.parametrize(("constraint", "violate"), CASES)
def test_constraint_rejects(session, constraint, violate):
    with pytest.raises(IntegrityError) as exc:
        violate(session)
    assert constraint in str(exc.value)


def test_one_production_line_allocated_to_several_batch_lines(session):
    """一行生产明细可以分给多张订单的批次明细（按产品聚合，规则 8.4）。"""
    line = b.production_line(session, b.production_order(session), quantity=10)
    b.production_allocation(session, line, b.batch_line(session), quantity=4)
    b.production_allocation(session, line, b.batch_line(session), quantity=6)


def test_one_shipment_combines_several_batches(session):
    """一次出运可以合并多批（规则 8.2）；同一批可以有安装、上线、验收各一次（规则 8.5）。"""
    o = b.order(session)
    d1, d2 = b.order_delivery(session, o), b.order_delivery(session, o)
    sh = b.shipment(session)
    b.shipment_batch(session, sh, d1)
    b.shipment_batch(session, sh, d2)
    for event_type in ("installed", "commissioned", "accepted"):
        b.delivery_event(session, d1, event_type=event_type)


def test_receipts_and_nodes_are_many_to_many(session):
    """一个节点请款多次；一笔到账分给多个节点；一个节点分多笔到账（规则 7.8）。"""
    o = b.order(session)
    n1, n2 = b.order_payment_node(session, o), b.order_payment_node(session, o)
    b.payment_request(session, n1, requested_on=date(2026, 3, 1))
    b.payment_request(session, n1, requested_on=date(2026, 3, 20))
    r1 = b.payment_receipt(session, customer_id=o.customer_id, amount=40)
    r2 = b.payment_receipt(session, customer_id=o.customer_id, amount=20)
    b.receipt_allocation(session, r1, n1, amount=10)
    b.receipt_allocation(session, r1, n2, amount=30)
    b.receipt_allocation(session, r2, n1, amount=20)
