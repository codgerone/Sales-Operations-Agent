"""请款与交付事件：实际日期、交付环节先后（规则 8.11）、每批每种一次、归属不可改。"""

from datetime import date, timedelta

import builders as b
import pytest
from conftest import TODAY

from sales_ops.ledger import services
from sales_ops.ledger.errors import Duplicate, RuleViolation
from sales_ops.ledger.schemas import DeliveryEventCreate, DeliveryEventUpdate

TOMORROW = TODAY + timedelta(days=1)


@pytest.fixture
def batch(session) -> int:
    return b.order_delivery(session, b.order(session)).id


@pytest.fixture
def node(session) -> int:
    return b.order_payment_node(session, b.order(session)).id


def _event(s, batch: int, event_type: str, on: date):
    data = DeliveryEventCreate(order_delivery_id=batch, event_type=event_type, occurred_on=on)
    return services.create_delivery_event(s, data, today=TODAY)


def _out_of_order(call, *args, **kw) -> str:
    with pytest.raises(RuleViolation) as exc:
        call(*args, **kw)
    assert (exc.value.code, exc.value.rule) == ("delivery_steps_out_of_order", "8.11")
    return exc.value.detail


# ---------- 交付环节的先后 ----------


def test_events_in_order_same_day_allowed(session, batch):
    _event(session, batch, "installed", date(2026, 6, 10))
    _event(session, batch, "commissioned", date(2026, 6, 10))
    _out_of_order(_event, session, batch, "accepted", date(2026, 6, 9))
    _event(session, batch, "accepted", date(2026, 6, 10))


def test_skipped_steps_are_not_compared(session, batch):
    """没有上线投运：验收直接与安装比较。补登安装时也要与后面的验收比较。"""
    _event(session, batch, "accepted", date(2026, 6, 10))
    detail = _out_of_order(_event, session, batch, "installed", date(2026, 6, 11))
    assert "验收" in detail and "安装完成" in detail
    _event(session, batch, "installed", date(2026, 6, 10))


@pytest.mark.parametrize(
    ("shipment", "shipment_batch"),
    [
        ({"shipped_on": date(2026, 6, 10)}, {}),
        ({"arrived_on": date(2026, 6, 10)}, {}),
        ({"customs_cleared_on": date(2026, 6, 10)}, {}),
        ({}, {"delivered_on": date(2026, 6, 10)}),
    ],
)
def test_events_compared_with_every_shipment_step(session, shipment, shipment_batch):
    d = b.order_delivery(session, b.order(session))
    b.shipment_batch(session, b.shipment(session, **shipment), d, **shipment_batch)
    _out_of_order(_event, session, d.id, "accepted", date(2026, 6, 9))
    _event(session, d.id, "accepted", date(2026, 6, 10))


def test_other_batches_do_not_matter(session, batch):
    _event(session, batch, "installed", date(2026, 6, 10))
    other = b.order_delivery(session, b.order(session)).id
    _event(session, other, "accepted", date(2026, 6, 1))


def test_update_event_date(session, batch):
    _event(session, batch, "installed", date(2026, 6, 10))
    accepted = _event(session, batch, "accepted", date(2026, 6, 20))

    def move(on: date):
        data = DeliveryEventUpdate(occurred_on=on)
        return services.update_delivery_event(
            session, accepted.id, data, today=TODAY, expected_version=None
        )

    _out_of_order(move, date(2026, 6, 9))
    assert move(date(2026, 6, 10)).occurred_on == date(2026, 6, 10)


def test_second_acceptance_is_duplicate_whatever_the_date(session, batch):
    _event(session, batch, "installed", date(2026, 6, 10))
    _event(session, batch, "accepted", date(2026, 6, 20))
    for on in (date(2026, 6, 1), date(2026, 7, 1)):
        with pytest.raises(Duplicate) as exc:
            _event(session, batch, "accepted", on)
        assert exc.value.constraint == "uq_delivery_event_order_delivery_id_event_type"


# ---------- 接口 ----------


def test_api_event_crud(client, batch):
    body = {"order_delivery_id": batch, "event_type": "accepted", "occurred_on": "2026-06-01"}
    r = client.post("/delivery-events", json={**body, "ref_no": "ACC-1"})
    assert r.status_code == 201, r.text
    created = r.json()
    url = f"/delivery-events/{created['id']}"
    new = {"id": created["id"], "version": 1}
    assert created == {**body, **new, "ref_no": "ACC-1", "note": None}
    assert client.get(url).json() == created
    assert client.patch(url, json={"ref_no": None}).json() == {
        **created,
        "version": 2,
        "ref_no": None,
    }
    r = client.post("/delivery-events", json=body)
    assert (r.status_code, r.json()["code"]) == (409, "duplicate")
    assert client.delete(url).status_code == 204
    assert client.get(url).json()["code"] == "not_found"


def test_api_request_crud(client, node):
    body = {"order_payment_node_id": node, "requested_on": "2026-06-01"}
    r = client.post("/payment-requests", json=body)
    assert r.status_code == 201, r.text
    created = r.json()
    url = f"/payment-requests/{created['id']}"
    new = {"id": created["id"], "version": 1}
    assert client.get(url).json() == created == {**body, **new, "invoice_no": None}
    assert client.patch(url, json={"invoice_no": "INV-1"}).json()["invoice_no"] == "INV-1"
    assert client.post("/payment-requests", json=body).status_code == 201  # 可以请款多次
    assert client.delete(url).status_code == 204
    assert client.patch(url, json={}).json()["code"] == "not_found"


@pytest.mark.parametrize("path", ["/delivery-events", "/payment-requests"])
def test_api_dates_references_and_ownership(client, batch, node, path):
    body, owner, day = {
        "/delivery-events": (
            {"order_delivery_id": batch, "event_type": "installed"},
            "order_delivery_id",
            "occurred_on",
        ),
        "/payment-requests": (
            {"order_payment_node_id": node},
            "order_payment_node_id",
            "requested_on",
        ),
    }[path]
    r = client.post(path, json={**body, day: str(TOMORROW)})
    assert (r.status_code, r.json()["code"]) == (422, "actual_date_in_future")
    r = client.post(path, json={**body, owner: 0, day: str(TODAY)})
    assert r.json()["code"] == "reference_not_found"
    assert r.json()["errors"][0]["loc"] == ["body", owner]

    r = client.post(path, json={**body, day: str(TODAY)})
    assert r.status_code == 201
    url = f"{path}/{r.json()['id']}"
    assert client.patch(url, json={day: str(TOMORROW)}).json()["code"] == "actual_date_in_future"
    assert client.patch(url, json={owner: body[owner]}).json()["code"] == "ownership_immutable"
    assert client.patch(url, json={day: None}).json()["code"] == "validation_error"


def test_api_event_type_cannot_change(client, session, batch):
    e = b.delivery_event(session, b.order_delivery(session, b.order(session)))
    r = client.patch(f"/delivery-events/{e.id}", json={"event_type": "installed"})
    assert (r.json()["code"], r.json()["rule"]) == ("ownership_immutable", "9.3")
