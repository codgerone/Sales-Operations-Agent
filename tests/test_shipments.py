"""出运与批次：Q3 规则 5、8、9、10、11；批次整体替换；接口的状态码与格式。"""

from datetime import date, timedelta
from itertools import pairwise

import builders as b
import pytest
from conftest import TODAY

from sales_ops.ledger import models as m
from sales_ops.ledger import queries, services
from sales_ops.ledger.errors import Duplicate, ReferenceNotFound, RuleViolation
from sales_ops.ledger.schemas import ShipmentCreate, ShipmentUpdate

TOMORROW = TODAY + timedelta(days=1)


@pytest.fixture
def project(session) -> int:
    return b.project(session).id


def _batch(s, project: int, incoterm: str | None = "DAP") -> int:
    return b.order_delivery(s, b.order(s, project_id=project, incoterm=incoterm)).id


def _body(project: int, *batches, **kw) -> dict:
    """batches：批次 id，或 (批次 id, 该批的其他字段)。"""
    rows = [x if isinstance(x, tuple) else (x, {}) for x in batches]
    return {
        "project_id": project,
        "shipment_no": "S-1",
        "batches": [{"order_delivery_id": i, **f} for i, f in rows],
        **kw,
    }


def _create(s, body):
    return services.create_shipment(s, ShipmentCreate(**body), today=TODAY)


def _update(s, id, **body):
    return services.update_shipment(
        s, id, ShipmentUpdate(**body), today=TODAY, expected_version=None
    )


def _rejected(code: str, rule: str, call, *args, **kw) -> None:
    with pytest.raises(RuleViolation) as exc:
        call(*args, **kw)
    assert (exc.value.code, exc.value.rule) == (code, rule)


# ---------- 规则 ----------


def test_only_batches_of_own_project(session, project):
    mine, other = _batch(session, project), _batch(session, b.project(session).id)
    _rejected("cross_project_batch", "2.4", _create, session, _body(project, mine, other))
    second = _batch(session, project)  # 同一项目的另一张订单可以
    assert len(_create(session, _body(project, mine, second)).batches) == 2


@pytest.mark.parametrize("field", ["est_delivered_on", "delivered_on"])
@pytest.mark.parametrize("incoterm", ["EXW", "FCA", "FOB", "CIF", "CIP", None])
def test_delivery_date_rejected_outside_d_group(session, project, incoterm, field):
    batch = _batch(session, project, incoterm)
    body = _body(project, (batch, {field: date(2026, 6, 1)}))
    _rejected("delivery_date_not_d_group", "8.8", _create, session, body)


@pytest.mark.parametrize("incoterm", ["DAP", "DPU", "DDP"])
def test_delivery_date_allowed_for_d_group(session, project, incoterm):
    day = date(2026, 6, 1)
    batch = _batch(session, project, incoterm)
    out = _create(session, _body(project, (batch, {"delivered_on": day, "est_delivered_on": day})))
    assert out.batches[0].delivered_on == day


def test_required_delivery_date_allowed_for_any_incoterm(session, project):
    batch = _batch(session, project, "FOB")
    _create(session, _body(project, (batch, {"required_delivery_date": date(2027, 6, 1)})))


def test_customs_date_needs_a_ddp_batch(session, project):
    dap, ddp = _batch(session, project), _batch(session, project, "DDP")
    day = date(2026, 6, 1)
    body = _body(project, dap, customs_cleared_on=day)
    _rejected("customs_date_not_ddp", "8.8", _create, session, body)
    out = _create(session, _body(project, dap, ddp, customs_cleared_on=day))
    # 去掉 DDP 批次而清关日还在：同样违反
    batches = [{"order_delivery_id": dap}]
    _rejected("customs_date_not_ddp", "8.8", _update, session, out.id, batches=batches)
    _update(session, out.id, batches=batches, customs_cleared_on=None)


STEPS = ["shipped_on", "arrived_on", "customs_cleared_on", "delivered_on"]


@pytest.mark.parametrize(("earlier", "later"), list(pairwise(STEPS)))
def test_steps_within_shipment(session, project, earlier, later):
    batch = _batch(session, project, "DDP")

    def body(later_day: date) -> dict:
        days = {earlier: date(2026, 6, 10), later: later_day}
        delivered = {k: days.pop(k) for k in ("delivered_on",) if k in days}
        return _body(project, (batch, delivered), **days)

    _rejected("delivery_steps_out_of_order", "8.11", _create, session, body(date(2026, 6, 9)))
    _create(session, body(date(2026, 6, 10)))


def test_shipment_dates_compared_with_events(session, project):
    """改出运日期时，与这一批已登记的交付事件比较；另一批的事件不影响。"""
    batch, other = _batch(session, project), _batch(session, project)
    out = _create(session, _body(project, batch, other))
    session.add(
        m.DeliveryEvent(
            order_delivery_id=batch, event_type="installed", occurred_on=date(2026, 6, 10)
        )
    )
    late = {"delivered_on": date(2026, 6, 11)}
    _rejected(
        "delivery_steps_out_of_order",
        "8.11",
        _update,
        session,
        out.id,
        batches=[{"order_delivery_id": batch, **late}, {"order_delivery_id": other}],
    )
    _update(
        session,
        out.id,
        batches=[{"order_delivery_id": batch}, {"order_delivery_id": other, **late}],
    )


@pytest.mark.parametrize("field", ["requested_on", *STEPS])
def test_actual_dates_not_after_today(session, project, field):
    """未来的日期先于其他规则报告；预计与要求的日期不受限。"""
    batch = _batch(session, project, "DDP")

    def body(day: date) -> dict:
        if field == "delivered_on":
            return _body(project, (batch, {field: day}))
        return _body(project, batch, **{field: day})

    _rejected("actual_date_in_future", "9.1", _create, session, body(TOMORROW))
    planned = {"required_delivery_date": TOMORROW, "est_delivered_on": TOMORROW}
    ok = body(TODAY) | {"etd": TOMORROW, "eta": TOMORROW}
    ok["batches"][0] |= planned
    _create(session, ok)


def test_batches_required_and_unique(session, project):
    batch = _batch(session, project)
    _rejected("children_required", "ER 图", _create, session, _body(project))
    with pytest.raises(Duplicate):
        _create(session, _body(project, batch, batch))
    out = _create(session, _body(project, batch))
    _rejected("children_required", "ER 图", _update, session, out.id, batches=[])
    with pytest.raises(Duplicate) as exc:  # 一批只在一次出运中（规则 8.2）
        _create(session, _body(project, batch, shipment_no="S-2"))
    assert exc.value.constraint == "uq_shipment_batch_order_delivery_id"


def test_unknown_references(session, project):
    with pytest.raises(ReferenceNotFound) as exc:
        _create(session, _body(project, _batch(session, project), 0))
    assert exc.value.field == ("batches", 1, "order_delivery_id")
    with pytest.raises(ReferenceNotFound) as exc:
        _create(session, _body(0, _batch(session, project)))
    assert exc.value.field == ("project_id",)


# ---------- 修改 ----------


def test_update_replaces_batches_in_place(session, project):
    b1, b2, b3 = (_batch(session, project) for _ in range(3))
    required = {"required_delivery_date": date(2026, 6, 1)}
    out = _create(session, _body(project, (b1, required), b2))
    old = {x.order_delivery_id: x.id for x in out.batches}
    _rejected(
        "cross_project_batch",
        "2.4",
        _update,
        session,
        out.id,
        batches=[{"order_delivery_id": _batch(session, b.project(session).id)}],
    )
    assert queries.get_shipment(session, out.id) == out

    delivered = {"delivered_on": date(2026, 6, 2)}
    new = _update(
        session, out.id, batches=[{"order_delivery_id": b1, **delivered}, {"order_delivery_id": b3}]
    )
    rows = {x.order_delivery_id: x for x in new.batches}
    assert set(rows) == {b1, b3}
    assert rows[b1].id == old[b1]
    # 整体替换：没写的字段清空
    assert (rows[b1].delivered_on, rows[b1].required_delivery_date) == (date(2026, 6, 2), None)
    _create(session, _body(project, b2, shipment_no="S-2"))  # 移出的批次可以进别的出运


# ---------- 接口 ----------


def test_api_crud(client, session, project):
    batch = _batch(session, project)
    r = client.post("/shipments", json=_body(project, batch, etd="2026-06-01"))
    assert r.status_code == 201, r.text
    created = r.json()
    url = f"/shipments/{created['id']}"
    assert client.get(url).json() == created
    assert client.get(f"/projects/{project}").json()["shipments"] == [created]
    out = client.patch(url, json={"shipped_on": "2026-06-03", "etd": None}).json()
    assert out == {**created, "version": 2, "shipped_on": "2026-06-03", "etd": None}

    r = client.patch(url, json={"arrived_on": "2026-06-02"})
    assert (r.status_code, r.json()["code"], r.json()["rule"]) == (
        422,
        "delivery_steps_out_of_order",
        "8.11",
    )
    assert client.patch(url, json={"project_id": project}).json()["code"] == "ownership_immutable"
    assert client.patch(url, json={"shipment_no": None}).json()["code"] == "validation_error"
    r = client.post("/shipments", json=_body(project, _batch(session, project)))
    assert (r.status_code, r.json()["constraint"]) == (409, "uq_shipment_shipment_no")

    assert client.delete(url).status_code == 204
    assert client.get(url).json()["code"] == "not_found"
