"""审计（规则 9.5）：每次登记、修改、删除都留下记录；被拒绝的、没有实际改动的不留。"""

import json
from collections import Counter
from decimal import Decimal

import builders as b
import pytest
from resources import SAMPLES
from sqlalchemy import select

from sales_ops.db import Base
from sales_ops.ledger import models as m
from sales_ops.ledger import services
from sales_ops.ledger.audit import (
    AUDITED,
    AUDITED_CHILDREN,
    AUDITED_ROOTS,
    EXEMPT,
    AuditError,
    clear_audit,
    start_audit,
)
from sales_ops.ledger.schemas import CustomerCreate, CustomerUpdate
from sales_ops.ledger.vocab import AuditPath


def _operations(session) -> list[tuple[m.AuditOperation, list[m.AuditChange]]]:
    """全部操作，先后有序；每个操作带它的记录变化。"""
    changes = session.scalars(select(m.AuditChange).order_by(m.AuditChange.id)).all()
    return [
        (op, [c for c in changes if c.operation_id == op.id])
        for op in session.scalars(select(m.AuditOperation).order_by(m.AuditOperation.id))
    ]


def _counts(changes: list[m.AuditChange]) -> Counter:
    return Counter((c.table_name, c.action) for c in changes)


@pytest.fixture(params=SAMPLES)
def sample(request, session):
    return SAMPLES[request.param](session)


# ---------- 每类资源 ----------


def test_create_update_delete_are_recorded(client, session, sample):
    r = client.post(sample.path, params={"reason": " 首次登记 "}, json=sample.create)
    assert r.status_code == 201, r.text
    created = r.json()
    url = f"{sample.path}/{created['id']}"
    updated = client.patch(url, params={"reason": "更正"}, json=sample.change).json()
    assert client.delete(url).status_code == 204

    (op1, creates), (op2, updates), (op3, deletes) = _operations(session)
    assert [op.reason for op in (op1, op2, op3)] == ["首次登记", "更正", None]
    assert {op.path for op in (op1, op2, op3)} == {"manual"}

    rows = {sample.table: 1, **sample.children}
    assert _counts(creates) == {(t, "create"): n for t, n in rows.items()}
    assert _counts(updates) == {(sample.table, "update"): 1}
    assert _counts(deletes) == {(t, "delete"): n for t, n in rows.items()}

    # 根的改前、改后与接口当时的输出一致（多出 created_at）
    def root(changes):
        (change,) = [c for c in changes if c.table_name == sample.table]
        assert change.row_id == created["id"]
        return change

    def matches(row: dict, out: dict) -> bool:
        return {k: row[k] for k in out if k in row} == {k: v for k, v in out.items() if k in row}

    assert root(creates).before is None and matches(root(creates).after, created)
    assert matches(root(updates).before, created) and matches(root(updates).after, updated)
    assert root(deletes).before == root(updates).after and root(deletes).after is None
    assert "created_at" in root(creates).after

    # 删除时每条子记录都留下了内容，与登记时相同
    def children(changes, side: str):
        return sorted(
            (c.table_name, c.row_id, json.dumps(getattr(c, side), sort_keys=True))
            for c in changes
            if c.table_name != sample.table
        )

    assert children(deletes, "before") == children(creates, "after")


def test_rejected_and_unchanged_requests_leave_nothing(client, session, sample):
    created = client.post(sample.path, json=sample.create).json()
    url = f"{sample.path}/{created['id']}"
    assert client.patch(url, json={}).status_code == 200
    field = next(iter(sample.change))
    assert client.patch(url, json={field: created[field]}).status_code == 200
    assert client.patch(url, params={"version": 9}, json=sample.change).status_code == 409
    assert client.delete(url, params={"version": 9}).status_code == 409
    assert len(_operations(session)) == 1


# ---------- 子记录与数值 ----------


def test_replacing_children_records_each_row(client, session):
    """到账 30 = 10 + 20 改成 25 = 25：一条分配改了，一条删了，同属一个操作。"""
    s = SAMPLES["payment_receipt"](session)
    created = client.post(s.path, json=s.create).json()
    kept, removed = created["allocations"]
    body = {
        "amount": "25",
        "allocations": [
            {"order_payment_node_id": kept["order_payment_node_id"], "amount": "25"},
        ],
    }
    client.patch(f"{s.path}/{created['id']}", json=body)
    _, (_, changes) = _operations(session)
    found = {(c.table_name, c.row_id): (c.action, c.before, c.after) for c in changes}
    assert len(found) == len(changes) == 3
    action, before, after = found["payment_receipt", created["id"]]
    assert (action, before["amount"], after["amount"]) == ("update", "30.00", "25.00")
    assert (before["version"], after["version"]) == (1, 2)
    assert before["received_on"] == "2026-05-01"
    action, before, after = found["receipt_allocation", kept["id"]]
    assert (action, before["amount"], after["amount"]) == ("update", "10.00", "25.00")
    action, before, after = found["receipt_allocation", removed["id"]]
    assert (action, before["amount"], after) == ("delete", "20.00", None)


def test_removed_production_line_records_its_allocations(client, session):
    """中途多次 flush 仍是一个操作；去掉的明细与它的分配都有记录。"""
    s = SAMPLES["production_order"](session)
    created = client.post(s.path, json=s.create).json()
    kept, removed = created["lines"]
    old, new = s.create["lines"]
    body = {"lines": [{**old, "id": kept["id"]}, {**new, "spec_note": "新增"}]}
    assert client.patch(f"{s.path}/{created['id']}", json=body).status_code == 200
    _, (_, changes) = _operations(session)
    assert _counts(changes) == {
        ("production_order", "update"): 1,
        ("production_line", "create"): 1,
        ("production_line", "delete"): 1,
        ("production_allocation", "create"): 1,
        ("production_allocation", "delete"): 1,
    }
    deleted = {c.table_name: c for c in changes if c.action == "delete"}
    assert deleted["production_line"].row_id == removed["id"]
    allocation = removed["allocations"][0]
    assert deleted["production_allocation"].before["quantity"] == allocation["quantity"] == "2.000"


# ---------- 上下文 ----------


def test_reason_is_limited(client):
    r = client.post(
        "/customers", params={"reason": "长" * 501}, json={"name": "X", "country": "PER"}
    )
    assert r.json()["errors"][0]["loc"] == ["query", "reason"]


def test_write_without_context_fails(session):
    clear_audit(session)
    with pytest.raises(AuditError, match="customer"):
        services.create_customer(session, CustomerCreate(name="X", country="PER"))


def test_context_lasts_one_transaction(session):
    """提交之后要重新说明；同一事务中的多次写入属于一个操作。"""
    start_audit(session, AuditPath.MANUAL, "一次导入")
    c = services.create_customer(session, CustomerCreate(name="X", country="PER"))
    services.update_customer(session, c.id, CustomerUpdate(name="Y"), expected_version=1)
    session.commit()
    ((op, changes),) = _operations(session)
    assert op.reason == "一次导入"
    assert _counts(changes) == {("customer", "create"): 1, ("customer", "update"): 1}
    with pytest.raises(AuditError):
        services.update_customer(session, c.id, CustomerUpdate(name="Z"), expected_version=2)


def test_unknown_previous_value_fails(session):
    """对象过期后没有重新加载就赋值：取不到改前的值，报错，不写残缺的记录。"""
    c = b.customer(session)
    start_audit(session, AuditPath.MANUAL)
    session.expire(c)
    c.name = "新"
    with pytest.raises(AuditError, match="customer.name"):
        session.flush()


def test_audit_and_business_change_roll_back_together(session):
    session.commit()
    start_audit(session, AuditPath.MANUAL)
    c = services.create_customer(session, CustomerCreate(name="X", country="PER"))
    assert len(_operations(session)) == 1
    session.rollback()
    assert session.get(m.Customer, c.id) is None
    assert _operations(session) == []


def test_values_are_stored_in_column_precision(session):
    """改前、改后的写法一致：输入 12.5，存 12.50。"""
    start_audit(session, AuditPath.MANUAL)
    b.payment_receipt(session, customer_id=b.customer(session).id, amount=Decimal("12.5"))
    ((_, changes),) = _operations(session)
    assert changes[-1].after["amount"] == "12.50"


# ---------- 查询接口 ----------


def _history(client, **params) -> dict:
    r = client.get("/audit/operations", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_api_history_of_one_record(client, session):
    """只改了子记录的操作也在根的历史中；别的记录不在；删除后仍可查。"""
    s = SAMPLES["payment_receipt"](session)
    created = client.post(s.path, json=s.create).json()
    client.post("/customers", json={"name": "别的", "country": "PER"})
    first, second = s.create["allocations"]
    swapped = [{**first, "amount": "20"}, {**second, "amount": "10"}]
    client.patch(f"{s.path}/{created['id']}", json={"allocations": swapped})
    client.delete(f"{s.path}/{created['id']}", params={"reason": "重复登记"})

    page = _history(client, table="payment_receipt", id=created["id"])
    assert page["total"] == 3
    delete, swap, create = page["items"]
    assert [len(op["changes"]) for op in (delete, swap, create)] == [3, 3, 3]
    assert (delete["path"], delete["reason"]) == ("manual", "重复登记")
    assert {c["changed"] is None for c in delete["changes"] + create["changes"]} == {True}
    root, *allocations = sorted(swap["changes"], key=lambda c: c["table_name"])
    assert root["changed"] == {"version": {"before": 1, "after": 2}}
    assert [a["changed"] for a in allocations] == [
        {"amount": {"before": "10.00", "after": "20.00"}},
        {"amount": {"before": "20.00", "after": "10.00"}},
    ]


def test_api_recent_operations(client):
    for name in ("一", "二", "三"):
        client.post("/customers", json={"name": name, "country": "PER"})
    page = _history(client, limit=2)
    assert page["total"] == 3
    assert [op["changes"][0]["after"]["name"] for op in page["items"]] == ["三", "二"]
    assert page["items"][0]["recorded_at"].endswith("+08:00")
    last = _history(client, limit=2, offset=2)["items"]
    assert [op["changes"][0]["after"]["name"] for op in last] == ["一"]


def test_api_no_history_is_empty(client):
    assert _history(client, table="customer", id=0) == {"items": [], "total": 0}


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"table": "customer"}, "id"),
        ({"id": 1}, "table"),
        ({"table": "contract", "id": 1}, "table"),
    ],
)
def test_api_table_and_id_go_together(client, params, field):
    r = client.get("/audit/operations", params=params)
    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert r.json()["errors"][0]["loc"] == ["query", field]


# ---------- 没有遗漏的表 ----------


def test_every_table_is_audited_or_exempt():
    assert AUDITED & EXEMPT == set()
    # 只看台账的表：其他模块的表不归审计管，台账也不知道它们存在
    ledger = {
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if mapper.class_.__module__ == m.__name__
    }
    assert AUDITED | EXEMPT == ledger


def test_every_root_and_cascading_child_is_sampled(session):
    """审计清单中的每个根、每张有级联外键的子表，都在上面的删除用例中。"""
    samples = [make(session) for make in SAMPLES.values()]
    assert {s.table for s in samples} == set(AUDITED_ROOTS)
    cascading = {
        table
        for table in AUDITED
        for fk in Base.metadata.tables[table].foreign_keys
        if fk.ondelete == "CASCADE"
    }
    assert cascading == set(AUDITED_CHILDREN)
    assert {child for s in samples for child in s.children} == cascading
