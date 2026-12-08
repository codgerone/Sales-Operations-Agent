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
