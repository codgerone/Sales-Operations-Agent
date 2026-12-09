"""删除规则：归属的子表随父行删除；仍被引用的主数据与被引用的行拒绝删除。"""

import builders as b
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from sales_ops.business import models as m


def _count(s, model, **where) -> int:
    stmt = select(func.count()).select_from(model).filter_by(**where)
    return s.execute(stmt).scalar_one()


def _full_contract(s) -> m.Contract:
    """一份各子表都有行的合同，含批次与条款互相引用的环。"""
    c = b.contract(s)
    v2 = b.contract_version(s, c, version_no=2)
    change = b.contract_change(s, v2)
    i = b.contract_item(s, c)
    d1, d2 = b.contract_delivery(s, c), b.contract_delivery(s, c)
    b.contract_delivery_line(s, c, d1, i)
    b.contract_delivery_line(s, c, d2, i)
    advance = b.contract_payment_term(s, c)
    b.contract_payment_term(s, c, applies_to="one_batch", contract_delivery_id=d2.id)
    d1.due_anchor = "payment_received"
    d1.due_offset_days = 60
    d1.anchor_payment_term_id = advance.id
    s.flush()
    c.change = change
    return c


CONTRACT_CHILDREN = [
    m.ContractVersion,
    m.ContractItem,
    m.ContractDelivery,
    m.ContractDeliveryLine,
    m.ContractPaymentTerm,
]


def test_deleting_contract_deletes_its_rows(session):
    c = _full_contract(session)
    kept = _full_contract(session)  # 另一份合同不受影响

    session.execute(delete(m.Contract).where(m.Contract.id == c.id))

    for model in CONTRACT_CHILDREN:
        assert _count(session, model, contract_id=c.id) == 0, model.__tablename__
        assert _count(session, model, contract_id=kept.id) > 0, model.__tablename__
    assert _count(session, m.ContractChange, id=c.change.id) == 0
    assert _count(session, m.ContractChange, id=kept.change.id) == 1


def test_deleting_contract_item_deletes_its_delivery_lines(session):
    c = b.contract(session)
    i = b.contract_item(session, c)
    b.contract_delivery_line(session, c, b.contract_delivery(session, c), i)

    session.execute(delete(m.ContractItem).where(m.ContractItem.id == i.id))

    assert _count(session, m.ContractDeliveryLine, contract_id=c.id) == 0


@pytest.mark.parametrize(
    ("model", "constraint"),
    [
        (m.Project, "fk_contract_project_id_project"),
        (m.Customer, "fk_contract_customer_id_customer"),
        (m.Product, "fk_contract_item_product_id_product"),
    ],
)
def test_master_data_in_use_cannot_be_deleted(session, model, constraint):
    c = b.contract(session)
    i = b.contract_item(session, c)
    row_id = {m.Project: c.project_id, m.Customer: c.customer_id, m.Product: i.product_id}[model]

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(model).where(model.id == row_id))
    assert constraint in str(exc.value)


def test_batch_referenced_by_a_term_cannot_be_deleted_alone(session):
    """合同内部的引用：单独删除被条款指向的批次被拒绝；删整份合同时一起删除（见上）。"""
    c = b.contract(session)
    d = b.contract_delivery(session, c)
    b.contract_payment_term(session, c, applies_to="one_batch", contract_delivery_id=d.id)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.ContractDelivery).where(m.ContractDelivery.id == d.id))
    assert "fk_contract_payment_term_contract_id_contract_delivery" in str(exc.value)


def _full_order(s) -> m.CustomerOrder:
    """一张各子表都有行的订单，含批次与节点互相引用的环。"""
    o = b.order(s)
    o.change = b.order_change(s, b.order_version(s, o, version_no=2))
    i = b.order_item(s, o)
    d1, d2 = b.order_delivery(s, o), b.order_delivery(s, o)
    b.order_delivery_line(s, o, d1, i)
    b.order_delivery_line(s, o, d2, i)
    advance = b.order_payment_node(s, o)
    b.order_payment_node(s, o, order_delivery_id=d2.id)
    d1.due_anchor = "payment_received"
    d1.due_offset_days = 60
    d1.anchor_payment_node_id = advance.id
    s.flush()
    return o


ORDER_CHILDREN = [
    m.OrderVersion,
    m.OrderItem,
    m.OrderDelivery,
    m.OrderDeliveryLine,
    m.OrderPaymentNode,
]


def test_deleting_order_deletes_its_rows(session):
    o = _full_order(session)
    kept = _full_order(session)

    session.execute(delete(m.CustomerOrder).where(m.CustomerOrder.id == o.id))

    for model in ORDER_CHILDREN:
        assert _count(session, model, order_id=o.id) == 0, model.__tablename__
        assert _count(session, model, order_id=kept.id) > 0, model.__tablename__
    assert _count(session, m.OrderChange, id=o.change.id) == 0
    assert _count(session, m.OrderChange, id=kept.change.id) == 1


def _order_based_on_contract(s):
    c = b.contract(s)
    item, batch, term = (
        b.contract_item(s, c),
        b.contract_delivery(s, c),
        b.contract_payment_term(s, c),
    )
    o = b.order(s, customer_id=c.customer_id, contract_id=c.id)
    v2 = b.contract_version(s, c, version_no=2)  # 合同行都引入自 v1，v2 只被订单版本引用
    b.order_version(s, o, contract_version_id=v2.id)
    b.order_item(s, o, contract_item_id=item.id, source="contract")
    b.order_delivery(s, o, contract_delivery_id=batch.id, source="contract")
    b.order_payment_node(s, o, contract_payment_term_id=term.id, source="contract")
    return {
        m.Contract: c.id,
        m.ContractVersion: v2.id,
        m.ContractItem: item.id,
        m.ContractDelivery: batch.id,
        m.ContractPaymentTerm: term.id,
    }


@pytest.mark.parametrize(
    ("model", "constraint"),
    [
        (m.Contract, "fk_customer_order_contract_id_contract"),
        (m.ContractVersion, "fk_order_version_contract_version_id_contract_version"),
        (m.ContractItem, "fk_order_item_contract_item_id_contract_item"),
        (m.ContractDelivery, "fk_order_delivery_contract_delivery_id_contract_delivery"),
        (
            m.ContractPaymentTerm,
            "fk_order_payment_node_contract_payment_term",
        ),
    ],
)
def test_contract_rows_an_order_is_based_on_cannot_be_deleted(session, model, constraint):
    """跨层引用：订单依据的合同、合同版本、合同行、批次、条款不能删除。"""
    ids = _order_based_on_contract(session)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(model).where(model.id == ids[model]))
    assert constraint in str(exc.value)


# ---------- 事实：生产 ----------


def test_deleting_production_order_deletes_its_lines_and_allocations(session):
    po = b.production_order(session)
    line = b.production_line(session, po)
    odl = b.batch_line(session)
    b.production_allocation(session, line, odl)

    session.execute(delete(m.ProductionOrder).where(m.ProductionOrder.id == po.id))

    assert _count(session, m.ProductionLine, production_order_id=po.id) == 0
    assert _count(session, m.ProductionAllocation, production_line_id=line.id) == 0
    assert _count(session, m.OrderDeliveryLine, id=odl.id) == 1  # 订单不受影响


def test_order_with_production_allocated_cannot_be_deleted(session):
    """开始生产后不能删订单（规则 4.5）：分配引用了它的批次明细。"""
    odl = b.batch_line(session)
    b.production_allocation(session, b.production_line(session, b.production_order(session)), odl)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.CustomerOrder).where(m.CustomerOrder.id == odl.order_id))
    assert "fk_production_allocation_order_delivery_line" in str(exc.value)


@pytest.mark.parametrize(
    ("model", "constraint"),
    [
        (m.Project, "fk_production_order_project_id_project"),
        (m.Product, "fk_production_line_product_id_product"),
    ],
)
def test_master_data_used_in_production_cannot_be_deleted(session, model, constraint):
    po = b.production_order(session)
    line = b.production_line(session, po)
    row_id = {m.Project: po.project_id, m.Product: line.product_id}[model]

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(model).where(model.id == row_id))
    assert constraint in str(exc.value)


# ---------- 事实：出运与交付 ----------


def test_deleting_shipment_deletes_its_batches_only(session):
    o = b.order(session)
    d = b.order_delivery(session, o)
    sh = b.shipment(session)
    b.shipment_batch(session, sh, d)

    session.execute(delete(m.Shipment).where(m.Shipment.id == sh.id))

    assert _count(session, m.ShipmentBatch, shipment_id=sh.id) == 0
    assert _count(session, m.OrderDelivery, id=d.id) == 1


@pytest.mark.parametrize(
    ("fact", "constraint"),
    [
        ("shipment_batch", "fk_shipment_batch_order_delivery_id_order_delivery"),
        ("delivery_event", "fk_delivery_event_order_delivery_id_order_delivery"),
    ],
)
def test_order_with_shipment_or_event_cannot_be_deleted(session, fact, constraint):
    o = b.order(session)
    d = b.order_delivery(session, o)
    if fact == "shipment_batch":
        b.shipment_batch(session, b.shipment(session), d)
    else:
        b.delivery_event(session, d)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.CustomerOrder).where(m.CustomerOrder.id == o.id))
    assert constraint in str(exc.value)


def test_project_with_shipment_cannot_be_deleted(session):
    sh = b.shipment(session)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.Project).where(m.Project.id == sh.project_id))
    assert "fk_shipment_project_id_project" in str(exc.value)


# ---------- 事实：收款 ----------


def test_deleting_receipt_deletes_its_allocations_only(session):
    node = b.order_payment_node(session, b.order(session))
    r = b.payment_receipt(session)
    b.receipt_allocation(session, r, node)

    session.execute(delete(m.PaymentReceipt).where(m.PaymentReceipt.id == r.id))

    assert _count(session, m.ReceiptAllocation, receipt_id=r.id) == 0
    assert _count(session, m.OrderPaymentNode, id=node.id) == 1


@pytest.mark.parametrize(
    ("fact", "constraint"),
    [
        ("payment_request", "fk_payment_request_order_payment_node_id_order_payment_node"),
        (
            "receipt_allocation",
            "fk_receipt_allocation_order_payment_node_id_order_payment_node",
        ),
    ],
)
def test_order_with_request_or_receipt_cannot_be_deleted(session, fact, constraint):
    o = b.order(session)
    node = b.order_payment_node(session, o)
    if fact == "payment_request":
        b.payment_request(session, node)
    else:
        b.receipt_allocation(session, b.payment_receipt(session), node)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.CustomerOrder).where(m.CustomerOrder.id == o.id))
    assert constraint in str(exc.value)


def test_customer_with_receipts_cannot_be_deleted(session):
    r = b.payment_receipt(session)

    with pytest.raises(IntegrityError) as exc:
        session.execute(delete(m.Customer).where(m.Customer.id == r.customer_id))
    assert "fk_payment_receipt_customer_id_customer" in str(exc.value)
