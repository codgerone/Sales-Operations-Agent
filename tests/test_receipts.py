"""到账与分配：Q3 规则 1–4、10、11 与归属不可改；子记录整体替换；接口的状态码与格式。"""

from datetime import date, timedelta
from types import SimpleNamespace

import builders as b
import pytest
from conftest import TODAY
from sqlalchemy import select

from sales_ops.ledger import models as m
from sales_ops.ledger import queries, services
from sales_ops.ledger.errors import Duplicate, ReferenceNotFound, RuleViolation
from sales_ops.ledger.schemas import ReceiptCreate, ReceiptUpdate


@pytest.fixture
def ctx(session) -> SimpleNamespace:
    """一张 USD 订单，两个付款节点：应收 100 与 50。"""
    o = b.order(session)
    n1 = b.order_payment_node(session, o, amount=100)
    n2 = b.order_payment_node(session, o, amount=50)
    return SimpleNamespace(order=o, customer=o.customer_id, n1=n1.id, n2=n2.id)


def _body(ctx, *allocations, **kw) -> dict:
    """allocations：(节点 id, 金额)；到账金额默认等于分配之和。"""
    return {
        "customer_id": ctx.customer,
        "received_on": "2026-05-01",
        "currency": "USD",
        "amount": str(sum(a for _, a in allocations)),
        "allocations": [{"order_payment_node_id": n, "amount": str(a)} for n, a in allocations],
        **kw,
    }


def _create(s, body):
    return services.create_receipt(s, ReceiptCreate(**body), today=TODAY)


def _update(s, id, **body):
    return services.update_receipt(s, id, ReceiptUpdate(**body), today=TODAY, expected_version=None)


def _rejected(code: str, rule: str, call, *args, **kw) -> RuleViolation:
    with pytest.raises(RuleViolation) as exc:
        call(*args, **kw)
    assert (exc.value.code, exc.value.rule) == (code, rule)
    return exc.value


def _alloc(node: int, amount) -> dict:
    return {"order_payment_node_id": node, "amount": str(amount)}


# ---------- 规则 ----------


def test_customer_mismatch(session, ctx):
    other = b.customer(session).id
    body = _body(ctx, (ctx.n1, 10), customer_id=other)
    _rejected("receipt_customer_mismatch", "7.12", _create, session, body)


def test_same_customer_other_project_is_allowed(session, ctx):
    """一笔到账可以分给不同项目的节点（规则 2.6）。"""
    o2 = b.order(session, customer_id=ctx.customer)
    assert o2.project_id != ctx.order.project_id
    n = b.order_payment_node(session, o2, amount=20)
    assert len(_create(session, _body(ctx, (ctx.n1, 10), (n.id, 20))).allocations) == 2


def test_currency_mismatch(session, ctx):
    body = _body(ctx, (ctx.n1, 10), currency="EUR")
    _rejected("receipt_currency_mismatch", "7.12", _create, session, body)


@pytest.mark.parametrize("amount", ["29.99", "30.01"])
def test_must_be_fully_allocated(session, ctx, amount):
    body = _body(ctx, (ctx.n1, 10), (ctx.n2, 20), amount=amount)
    _rejected("receipt_not_fully_allocated", "7.12", _create, session, body)


def test_node_received_up_to_receivable(session, ctx):
    """累计恰好等于应收可以，多一分就拒绝；按所有到账累计。"""
    _create(session, _body(ctx, (ctx.n1, 60)))
    e = _rejected("node_over_received", "7.13", _create, session, _body(ctx, (ctx.n1, 40.01)))
    assert "100.00" in e.detail and "60.00" in e.detail
    _create(session, _body(ctx, (ctx.n1, 40)))


def test_received_on_not_after_today(session, ctx):
    tomorrow = str(TODAY + timedelta(days=1))
    body = _body(ctx, (ctx.n1, 10), received_on=tomorrow)
    _rejected("actual_date_in_future", "9.1", _create, session, body)
    _create(session, {**body, "received_on": str(TODAY)})


def test_allocations_required(session, ctx):
    r = _create(session, _body(ctx, (ctx.n1, 10)))
    _rejected("children_required", "ER 图", _create, session, _body(ctx, amount="10"))
    _rejected("children_required", "ER 图", _update, session, r.id, allocations=[])


def test_repeated_node_and_unknown_references(session, ctx):
    with pytest.raises(Duplicate):
        _create(session, _body(ctx, (ctx.n1, 10), (ctx.n1, 20)))
    with pytest.raises(ReferenceNotFound) as exc:
        _create(session, _body(ctx, (ctx.n1, 10), (0, 20)))
    assert exc.value.field == ("allocations", 1, "order_payment_node_id")
    with pytest.raises(ReferenceNotFound) as exc:
        _create(session, _body(ctx, (ctx.n1, 10), currency="XXY"))
    assert exc.value.field == ("currency",)


# ---------- 修改 ----------


def test_update_checks_the_merged_state(session, ctx):
    """只传一个字段时，与没传的现有值合起来检查。"""
    r = _create(session, _body(ctx, (ctx.n1, 60)))
    _rejected("receipt_not_fully_allocated", "7.12", _update, session, r.id, amount="50")
    _rejected(
        "receipt_not_fully_allocated",
        "7.12",
        _update,
        session,
        r.id,
        allocations=[_alloc(ctx.n1, 50)],
    )
    _rejected("receipt_currency_mismatch", "7.12", _update, session, r.id, currency="EUR")
    assert queries.get_receipt(session, r.id) == r  # 被拒绝的修改没有留下任何改动


def test_update_does_not_count_its_own_old_allocation(session, ctx):
    """60 改成 100：节点应收 100，不能把原来的 60 也算进去。"""
    r = _create(session, _body(ctx, (ctx.n1, 60)))
    out = _update(session, r.id, amount="100", allocations=[_alloc(ctx.n1, 100)])
    assert out.amount == 100
    _rejected(
        "node_over_received",
        "7.13",
        _update,
        session,
        r.id,
        amount="101",
        allocations=[_alloc(ctx.n1, 101)],
    )


def test_update_replaces_allocations_in_place(session, ctx):
    """按节点对上的原行更新（id 不变），新的插入，没出现的删除。"""
    n3 = b.order_payment_node(session, ctx.order, amount=70).id
    r = _create(session, _body(ctx, (ctx.n1, 10), (ctx.n2, 20)))
    old = {a.order_payment_node_id: a.id for a in r.allocations}
    out = _update(session, r.id, allocations=[_alloc(ctx.n2, 5), _alloc(n3, 25)])
    new = {a.order_payment_node_id: (a.id, a.amount) for a in out.allocations}
    assert set(new) == {ctx.n2, n3}
    assert new[ctx.n2] == (old[ctx.n2], 5)


def test_delete_removes_allocations(session, ctx):
    r = _create(session, _body(ctx, (ctx.n1, 100)))
    services.delete_receipt(session, r.id, expected_version=None)
    stmt = select(m.ReceiptAllocation).filter_by(order_payment_node_id=ctx.n1)
    assert session.scalars(stmt).all() == []
    _create(session, _body(ctx, (ctx.n1, 100)))  # 节点又可以收满


# ---------- 接口 ----------


def test_api_crud(client, ctx):
    r = client.post("/receipts", json=_body(ctx, (ctx.n1, 60), bank_ref="B-1"))
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["amount"] == "60.00"  # 与 GET 一致，不是输入时的 "60"
    assert set(created["allocations"][0]) == {"id", "order_payment_node_id", "amount"}
    url = f"/receipts/{created['id']}"
    assert client.get(url).json() == created

    updated = client.patch(url, json={"bank_ref": None, "received_on": "2026-05-02"}).json()
    assert updated == {**created, "version": 2, "bank_ref": None, "received_on": "2026-05-02"}

    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    assert client.patch(url, json={}).json()["code"] == "not_found"


def test_api_list_by_customer(client, session, ctx):
    client.post("/receipts", json=_body(ctx, (ctx.n1, 1), received_on="2026-05-03"))
    client.post("/receipts", json=_body(ctx, (ctx.n1, 2), received_on="2026-05-01"))
    b.payment_receipt(session)  # 别的客户
    page = client.get("/receipts", params={"customer_id": ctx.customer, "limit": 1}).json()
    assert page["total"] == 2
    assert [(x["received_on"], x["allocations"][0]["amount"]) for x in page["items"]] == [
        ("2026-05-01", "2.00")
    ]


def test_api_rule_violation_format(client, ctx):
    r = client.post("/receipts", json=_body(ctx, (ctx.n1, 10), amount="20"))
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert (body["code"], body["rule"]) == ("receipt_not_fully_allocated", "7.12")


def test_api_ownership_is_immutable(client, ctx):
    rid = client.post("/receipts", json=_body(ctx, (ctx.n1, 10))).json()["id"]
    r = client.patch(f"/receipts/{rid}", json={"customer_id": ctx.customer})
    assert r.status_code == 422
    assert (r.json()["code"], r.json()["rule"]) == ("ownership_immutable", "9.3")


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"amount": "10.001"}, ["body", "amount"]),
        ({"amount": "0"}, ["body", "amount"]),
        ({"allocations": None}, ["body", "allocations"]),
        ({"received_on": None}, ["body", "received_on"]),
        ({"note": "x"}, ["body", "note"]),
    ],
)
def test_api_validation(client, ctx, change, loc):
    rid = client.post("/receipts", json=_body(ctx, (ctx.n1, 10))).json()["id"]
    r = client.patch(f"/receipts/{rid}", json=change)
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert r.json()["errors"][0]["loc"] == loc


def test_date_type_is_kept(session, ctx):
    assert _create(session, _body(ctx, (ctx.n1, 10))).received_on == date(2026, 5, 1)
