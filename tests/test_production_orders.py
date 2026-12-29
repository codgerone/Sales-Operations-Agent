"""生产订单、明细与分配：Q3 规则 5、6、7、10、11，规则 8.13；两层子记录的整体替换；接口的状态码与格式。"""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import builders as b
import pytest
from conftest import TODAY
from sqlalchemy import func, select

from sales_ops.ledger import models as m
from sales_ops.ledger import queries, services
from sales_ops.ledger.errors import (
    ConstraintViolation,
    Duplicate,
    ReferenceNotFound,
    RuleViolation,
)
from sales_ops.ledger.schemas import ProductionOrderCreate, ProductionOrderUpdate


def _target(s, project: int, product: int) -> int:
    """项目内一张新订单上的批次明细。"""
    o = b.order(s, project_id=project)
    item = b.order_item(s, o, product_id=product)
    return b.order_delivery_line(s, o, b.order_delivery(s, o), item).id


@pytest.fixture
def ctx(session) -> SimpleNamespace:
    """一个项目、两种产品；产品 p 有两张订单的批次明细 a1、a2，产品 q 有一行 c1。"""
    project, p, q = b.project(session).id, b.product(session).id, b.product(session).id
    return SimpleNamespace(
        project=project,
        p=p,
        q=q,
        a1=_target(session, project, p),
        a2=_target(session, project, p),
        c1=_target(session, project, q),
    )


def _line(product: int, *allocations, **kw) -> dict:
    """allocations：(批次明细 id, 数量)；行的数量默认等于分配之和。"""
    return {
        "product_id": product,
        "quantity": str(sum(n for _, n in allocations)),
        "allocations": [{"order_delivery_line_id": i, "quantity": str(n)} for i, n in allocations],
        **kw,
    }


def _body(ctx, *lines, **kw) -> dict:
    return {
        "project_id": ctx.project,
        "production_no": "P-1",
        "issued_on": "2026-03-01",
        "lines": list(lines),
        **kw,
    }


def _create(s, body):
    return services.create_production_order(s, ProductionOrderCreate(**body), today=TODAY)


def _update(s, id, **body):
    return services.update_production_order(
        s, id, ProductionOrderUpdate(**body), today=TODAY, expected_version=None
    )


def _rejected(code: str, rule: str, call, *args, **kw) -> None:
    with pytest.raises(RuleViolation) as exc:
        call(*args, **kw)
    assert (exc.value.code, exc.value.rule) == (code, rule)


# ---------- 规则 ----------


def test_only_batches_of_own_project(session, ctx):
    other = _target(session, b.project(session).id, ctx.p)
    body = _body(ctx, _line(ctx.p, (ctx.a1, 5), (other, 5)))
    _rejected("cross_project_batch", "2.4", _create, session, body)
    out = _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5), (ctx.a2, 5))))
    assert len(out.lines[0].allocations) == 2  # 同一项目的两张订单聚合成一行


def test_product_must_match(session, ctx):
    body = _body(ctx, _line(ctx.p, (ctx.a1, 5), (ctx.c1, 5)))
    _rejected("production_product_mismatch", "8.4", _create, session, body)
    out = _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5)), _line(ctx.q, (ctx.c1, 5))))
    lines = [_line(ctx.q, (ctx.a1, 5), id=out.lines[0].id)]  # 改产品时同样检查
    _rejected("production_product_mismatch", "8.4", _update, session, out.id, lines=lines)


@pytest.mark.parametrize("quantity", ["9.999", "10.001"])
def test_allocations_must_equal_line_quantity(session, ctx, quantity):
    line = _line(ctx.p, (ctx.a1, 4), (ctx.a2, 6))
    body = _body(ctx, {**line, "quantity": quantity})
    _rejected("production_allocation_mismatch", "8.12", _create, session, body)
    _create(session, _body(ctx, {**line, "quantity": "10.000"}))


@pytest.mark.parametrize("field", ["issued_on", "completed_on"])
def test_actual_dates_not_after_today(session, ctx, field):
    line = _line(ctx.p, (ctx.a1, 5))
    tomorrow = TODAY + timedelta(days=1)
    _rejected(
        "actual_date_in_future", "9.1", _create, session, _body(ctx, line, **{field: tomorrow})
    )
    _create(session, _body(ctx, line, **{field: TODAY}, required_by=tomorrow))


def test_children_required_on_both_levels(session, ctx):
    _rejected("children_required", "ER 图", _create, session, _body(ctx))
    body = _body(ctx, _line(ctx.p, (ctx.a1, 5)), _line(ctx.p, quantity="5"))
    _rejected("children_required", "ER 图", _create, session, body)
    out = _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5))))
    _rejected("children_required", "ER 图", _update, session, out.id, lines=[])


def test_repeats_and_unknown_references(session, ctx):
    with pytest.raises(Duplicate):
        _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5), (ctx.a1, 5))))
    # 同一批次明细可以出现在不同的行（有特殊要求的单独成行，规则 8.4）
    _create(
        session, _body(ctx, _line(ctx.p, (ctx.a1, 5)), _line(ctx.p, (ctx.a1, 1), spec_note="x"))
    )
    for lines, field in [
        ([_line(0, (ctx.a1, 5))], ("lines", 0, "product_id")),
        (
            [_line(ctx.p, (ctx.a1, 5)), _line(ctx.p, (ctx.a1, 5), (0, 5))],
            ("lines", 1, "allocations", 1, "order_delivery_line_id"),
        ),
    ]:
        with pytest.raises(ReferenceNotFound) as exc:
            _create(session, _body(ctx, *lines, production_no="P-2"))
        assert exc.value.field == field


def test_completed_before_issued(session, ctx):
    with pytest.raises(ConstraintViolation) as exc:
        _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5)), completed_on=date(2026, 2, 1)))
    assert exc.value.constraint == "ck_production_order_completed_after_issued"
    assert "完成" in exc.value.detail


def test_batch_line_produced_up_to_ordered_quantity(session, ctx):
    """订单要 10：各生产订单累计恰好 10 可以，多一点就拒绝（规则 8.13）。"""
    _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 6))))
    second = _body(ctx, _line(ctx.p, (ctx.a1, Decimal("4.001"))), production_no="P-2")
    _rejected("batch_line_over_produced", "8.13", _create, session, second)
    _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 4)), production_no="P-2"))


def test_lines_of_one_order_are_added_up(session, ctx):
    lines = [_line(ctx.p, (ctx.a1, 6)), _line(ctx.p, (ctx.a1, 5), spec_note="特殊要求")]
    _rejected("batch_line_over_produced", "8.13", _create, session, _body(ctx, *lines))


def test_update_does_not_count_its_own_old_quantity(session, ctx):
    """6 改成 10：不能把原来的 6 也算进去；改成 11 拒绝。"""
    out = _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 6))))
    line = out.lines[0].id
    _update(session, out.id, lines=[_line(ctx.p, (ctx.a1, 10), id=line)])
    lines = [_line(ctx.p, (ctx.a1, 11), id=line)]
    _rejected("batch_line_over_produced", "8.13", _update, session, out.id, lines=lines)


# ---------- 修改 ----------


def test_update_replaces_lines_in_place(session, ctx):
    """带 id 的行原地更新，不带 id 的新增，没出现的连同分配删除；行内的分配按批次明细对应。"""
    out = _create(
        session,
        _body(
            ctx, _line(ctx.p, (ctx.a1, 4), (ctx.a2, 6), spec_note="旧"), _line(ctx.q, (ctx.c1, 3))
        ),
    )
    kept, removed = out.lines
    old_a2 = next(a.id for a in kept.allocations if a.order_delivery_line_id == ctx.a2)
    new = _update(
        session,
        out.id,
        lines=[_line(ctx.p, (ctx.a2, 7), id=kept.id), _line(ctx.p, (ctx.a1, 2), spec_note="新")],
    )
    first, added = new.lines
    assert (first.id, first.quantity, first.spec_note) == (kept.id, 7, None)
    assert [(a.id, a.quantity) for a in first.allocations] == [(old_a2, 7)]
    assert added.id not in (kept.id, removed.id) and added.spec_note == "新"
    left = select(func.count()).select_from(m.ProductionAllocation)
    assert session.scalar(left.filter_by(production_line_id=removed.id)) == 0


def test_update_line_ids_belong_to_this_order(session, ctx):
    out = _create(session, _body(ctx, _line(ctx.p, (ctx.a1, 5))))
    other = _create(session, _body(ctx, _line(ctx.p, (ctx.a2, 5)), production_no="P-2"))
    line_id = other.lines[0].id
    with pytest.raises(ReferenceNotFound) as exc:
        _update(session, out.id, lines=[_line(ctx.p, (ctx.a1, 5), id=line_id)])
    assert exc.value.field == ("lines", 0, "id")
    same = _line(ctx.p, (ctx.a1, 5), id=out.lines[0].id)
    with pytest.raises(Duplicate):
        _update(session, out.id, lines=[same, same])
    assert queries.get_production_order(session, out.id) == out


# ---------- 接口 ----------


def test_api_crud(client, ctx):
    r = client.post("/production-orders", json=_body(ctx, _line(ctx.p, (ctx.a1, 5))))
    assert r.status_code == 201, r.text
    created = r.json()
    url = f"/production-orders/{created['id']}"
    assert created["lines"][0]["quantity"] == "5.000"
    assert client.get(url).json() == created
    assert client.get(f"/projects/{ctx.project}").json()["production_orders"] == [created]

    out = client.patch(url, json={"completed_on": "2026-04-01"}).json()
    assert out == {**created, "version": 2, "completed_on": "2026-04-01"}
    r = client.patch(url, json={"lines": [_line(ctx.p, (ctx.a1, 5), quantity="6")]})
    assert (r.status_code, r.json()["rule"]) == (422, "8.12")
    r = client.patch(url, json={"project_id": ctx.project})
    assert r.json()["code"] == "ownership_immutable"
    r = client.post("/production-orders", json=_body(ctx, _line(ctx.p, (ctx.a1, 5))))
    assert (r.status_code, r.json()["constraint"]) == (409, "uq_production_order_production_no")

    # 新建时明细不能带 id
    r = client.post("/production-orders", json=_body(ctx, _line(ctx.p, (ctx.a1, 5), id=1)))
    assert r.json()["errors"][0]["loc"] == ["body", "lines", 0, "id"]

    assert client.delete(url).status_code == 204
    assert client.get(url).json()["code"] == "not_found"
