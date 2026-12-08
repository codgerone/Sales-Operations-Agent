"""每条数据库约束一个用例：在合法数据上只改一处，断言错误中出现那条约束的名字。

约束清单见提案 docs/changes/v1.2.md 第 1 步"数据库约束"。
"""

from datetime import date

import builders as b
import pytest
from sqlalchemy.exc import IntegrityError


def _dup_project_code(s):
    b.project(s, code="DUP")
    b.project(s, code="DUP")


def _dup_product_model(s):
    b.product(s, model="DUP")
    b.product(s, model="DUP")


def _dup_contract_no(s):
    c = b.contract(s, contract_no="C-1")
    b.contract(s, customer_id=c.customer_id, contract_no="C-1")


def _dup_contract_version_no(s):
    c = b.contract(s)
    b.contract_version(s, c, version_no=1)


def _dup_contract_line_no(s):
    c = b.contract(s)
    b.contract_item(s, c, line_no=1)
    b.contract_item(s, c, line_no=1)


def _dup_contract_batch_no(s):
    c = b.contract(s)
    b.contract_delivery(s, c, batch_no=1)
    b.contract_delivery(s, c, batch_no=1)


def _dup_contract_seq(s):
    c = b.contract(s)
    b.contract_payment_term(s, c, seq=1)
    b.contract_payment_term(s, c, seq=1)


def _contract_item_with_other_contracts_version(s):
    c, other = b.contract(s), b.contract(s)
    b.contract_item(s, c, version_id=other.v1.id)


def _contract_delivery_line_crossing_contracts(target: str):
    """批次明细引用另一份合同的批次（target="delivery"）或明细（target="item"）。"""

    def violate(s):
        c, other = b.contract(s), b.contract(s)
        d = b.contract_delivery(s, other if target == "delivery" else c)
        i = b.contract_item(s, other if target == "item" else c)
        b.contract_delivery_line(s, c, d, i)

    return violate


def _contract_term_with_other_contracts_delivery(s):
    c, other = b.contract(s), b.contract(s)
    d = b.contract_delivery(s, other)
    b.contract_payment_term(s, c, applies_to="one_batch", contract_delivery_id=d.id)


def _contract_delivery_anchored_on_other_contracts_term(s):
    c, other = b.contract(s), b.contract(s)
    t = b.contract_payment_term(s, other)
    b.contract_delivery(
        s, c, due_anchor="payment_received", due_offset_days=30, anchor_payment_term_id=t.id
    )


def _contract_delivery_term_without_payment_anchor(s):
    c = b.contract(s)
    t = b.contract_payment_term(s, c)
    b.contract_delivery(s, c, due_anchor="shipped", due_offset_days=30, anchor_payment_term_id=t.id)


def _contract_change(**kw):
    return lambda s: b.contract_change(s, b.contract(s).v1, **kw)


def _contract_item(**kw):
    return lambda s: b.contract_item(s, b.contract(s), **kw)


def _contract_delivery(**kw):
    return lambda s: b.contract_delivery(s, b.contract(s), **kw)


def _contract_delivery_line(**kw):
    def violate(s):
        c = b.contract(s)
        b.contract_delivery_line(s, c, b.contract_delivery(s, c), b.contract_item(s, c), **kw)

    return violate


def _contract_term(**kw):
    return lambda s: b.contract_payment_term(s, b.contract(s), **kw)


def case(constraint: str, violate, note: str = ""):
    return pytest.param(constraint, violate, id=f"{constraint}-{note}" if note else constraint)


CASES = [
    # ---------- 主数据 ----------
    case("uq_project_code", _dup_project_code),
    case("ck_project_code_not_blank", lambda s: b.project(s, code="  ")),
    case("ck_project_awaiting_enum", lambda s: b.project(s, awaiting="invoice")),
    case("uq_product_model", _dup_product_model),
    case("ck_product_model_not_blank", lambda s: b.product(s, model="")),
    case("ck_product_product_type_enum", lambda s: b.product(s, product_type="hardware")),
    case("fk_customer_country_country", lambda s: b.customer(s, country="XYZ")),
    # ---------- 合同 ----------
    case("uq_contract_customer_id_contract_no", _dup_contract_no),
    case("ck_contract_contract_no_not_blank", lambda s: b.contract(s, contract_no=" ")),
    case("ck_contract_total_amount_non_negative", lambda s: b.contract(s, total_amount=-1)),
    case(
        "ck_contract_valid_range",
        lambda s: b.contract(s, valid_from=date(2026, 6, 1), valid_until=date(2026, 5, 31)),
    ),
    case("ck_contract_incoterm_enum", lambda s: b.contract(s, incoterm="FOB Shanghai")),
    case("fk_contract_currency_currency", lambda s: b.contract(s, currency="XYZ")),
    case("uq_contract_version_contract_id_version_no", _dup_contract_version_no),
    case(
        "ck_contract_version_doc_no_not_blank",
        lambda s: b.contract_version(s, b.contract(s), doc_no=""),
    ),
    case("ck_contract_change_change_type_enum", _contract_change(change_type="updated")),
    case(
        "ck_contract_change_added_without_before",
        _contract_change(change_type="added", before={"quantity": "1"}),
    ),
    case(
        "ck_contract_change_removed_without_after",
        _contract_change(change_type="removed", after={"quantity": "1"}),
    ),
    # ---------- 合同明细、批次、批次明细 ----------
    case("uq_contract_item_contract_id_line_no", _dup_contract_line_no),
    case("ck_contract_item_quantity_positive", _contract_item(quantity=0)),
    case("ck_contract_item_unit_price_non_negative", _contract_item(unit_price=-1)),
    case("ck_contract_item_amount_non_negative", _contract_item(amount=-1)),
    case(
        "fk_contract_item_contract_id_contract_version",
        _contract_item_with_other_contracts_version,
        "other-contracts-version",
    ),
    case("uq_contract_delivery_contract_id_batch_no", _dup_contract_batch_no),
    case("ck_contract_delivery_due_anchor_enum", _contract_delivery(due_anchor="invoiced")),
    case(
        "ck_contract_delivery_due_anchor_with_days",
        _contract_delivery(due_anchor="shipped"),
        "anchor-without-days",
    ),
    case(
        "ck_contract_delivery_due_anchor_with_days",
        _contract_delivery(due_offset_days=30),
        "days-without-anchor",
    ),
    case(
        "ck_contract_delivery_payment_anchor_has_term",
        _contract_delivery(due_anchor="payment_received", due_offset_days=30),
        "payment-anchor-without-term",
    ),
    case(
        "ck_contract_delivery_payment_anchor_has_term",
        _contract_delivery_term_without_payment_anchor,
        "term-without-payment-anchor",
    ),
    case(
        "fk_contract_delivery_contract_id_contract_payment_term",
        _contract_delivery_anchored_on_other_contracts_term,
        "other-contracts-term",
    ),
    case(
        "fk_contract_delivery_line_contract_id_contract_delivery",
        _contract_delivery_line_crossing_contracts("delivery"),
        "other-contracts-batch",
    ),
    case(
        "fk_contract_delivery_line_contract_id_contract_item",
        _contract_delivery_line_crossing_contracts("item"),
        "other-contracts-item",
    ),
    case("ck_contract_delivery_line_quantity_positive", _contract_delivery_line(quantity=-5)),
    # ---------- 合同付款条款 ----------
    case("uq_contract_payment_term_contract_id_seq", _dup_contract_seq),
    case("ck_contract_payment_term_payment_type_enum", _contract_term(payment_type="deposit")),
    case("ck_contract_payment_term_applies_to_enum", _contract_term(applies_to="each_item")),
    case("ck_contract_payment_term_amount_method_enum", _contract_term(amount_method="ratio")),
    case("ck_contract_payment_term_anchor_event_enum", _contract_term(anchor_event="invoiced")),
    case(
        "ck_contract_payment_term_one_batch_has_delivery",
        _contract_term(applies_to="one_batch"),
        "one-batch-without-batch",
    ),
    case(
        "ck_contract_payment_term_percent_method_has_percent",
        _contract_term(amount_method="percent", percent=None),
    ),
    case(
        "ck_contract_payment_term_fixed_method_has_amount",
        _contract_term(amount_method="fixed", percent=None, amount=None),
    ),
    case("ck_contract_payment_term_percent_range", _contract_term(percent=120), "120"),
    case("ck_contract_payment_term_percent_range", _contract_term(percent=0), "0"),
    case("ck_contract_payment_term_amount_non_negative", _contract_term(amount=-1)),
    case(
        "ck_contract_payment_term_anchor_with_days",
        _contract_term(anchor_event="contract_signed"),
    ),
    case(
        "fk_contract_payment_term_contract_id_contract_delivery",
        _contract_term_with_other_contracts_delivery,
        "other-contracts-batch",
    ),
]


@pytest.mark.parametrize(("constraint", "violate"), CASES)
def test_constraint_rejects(session, constraint, violate):
    with pytest.raises(IntegrityError) as exc:
        violate(session)
    assert constraint in str(exc.value)


def test_contracts_without_number_are_not_unique(session):
    """合同号为空（没写）的合同不受 (customer_id, contract_no) 唯一约束限制。"""
    c = b.contract(session)
    b.contract(session, customer_id=c.customer_id)


def test_one_batch_term_with_its_batch_is_accepted(session):
    c = b.contract(session)
    d = b.contract_delivery(session, c)
    b.contract_payment_term(session, c, applies_to="one_batch", contract_delivery_id=d.id)
