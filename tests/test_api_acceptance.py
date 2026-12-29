"""提案"怎么验收"的步骤，在演示项目上依次执行：V1.3 第 2 步、V1.4；以及演示数据符合登记时的全部规则。"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from conftest import TODAY
from sqlalchemy import select

from sales_ops.ledger import models as m
from sales_ops.ledger.demo import DEMO_PROJECT_CODE, seed_demo


@pytest.fixture
def demo(client, session) -> SimpleNamespace:
    seed_demo(session)
    pid = session.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE))

    def view() -> dict:
        return client.get(f"/projects/{pid}").json()

    v = view()
    a, b = v["orders"]
    return SimpleNamespace(
        view=view,
        customer_a=a["customer"]["id"],
        customer_b=b["customer"]["id"],
        balance=a["payment_nodes"][3]["id"],
        batches=[d["id"] for d in a["deliveries"]],
        shipment_a=v["shipments"][0],
        shipment_b=v["shipments"][1],
        initial=v,
    )


def _rejected(r, status: int, code: str, rule: str | None = None) -> None:
    assert r.status_code == status, r.text
    assert (r.json()["code"], r.json().get("rule")) == (code, rule)


def test_acceptance_steps(client, demo):
    def receipt(customer: int, amount: int, allocated: int, currency: str = "USD") -> dict:
        return {
            "customer_id": customer,
            "received_on": "2026-10-10",
            "currency": currency,
            "amount": amount,
            "allocations": [{"order_payment_node_id": demo.balance, "amount": allocated}],
        }

    def balance() -> tuple[str, str]:
        node = demo.view()["orders"][0]["payment_nodes"][3]
        return node["received"], node["outstanding"]

    a, b = demo.customer_a, demo.customer_b
    # 1–3
    r = client.post("/receipts", json=receipt(b, 5000, 5000))
    _rejected(r, 422, "receipt_customer_mismatch", "7.12")
    r = client.post("/receipts", json=receipt(a, 5000, 5000, "EUR"))
    _rejected(r, 422, "receipt_currency_mismatch", "7.12")
    r = client.post("/receipts", json=receipt(a, 5000, 4000))
    _rejected(r, 422, "receipt_not_fully_allocated", "7.12")
    # 4–7
    r = client.post("/receipts", json=receipt(a, 5000, 5000))
    assert r.status_code == 201
    url = f"/receipts/{r.json()['id']}"
    assert balance() == ("5000.00", "4600.00")
    r = client.post("/receipts", json=receipt(a, 5000, 5000))
    _rejected(r, 422, "node_over_received", "7.13")
    change = {"amount": 4000, "allocations": receipt(a, 0, 4000)["allocations"]}
    assert client.patch(url, json=change).status_code == 200
    assert balance() == ("4000.00", "5600.00")
    assert client.delete(url).status_code == 204
    assert balance() == ("0.00", "9600.00")
    # 8–9
    tomorrow = str(TODAY + timedelta(days=1))
    r = client.patch(f"/shipments/{demo.shipment_a['id']}", json={"arrived_on": tomorrow})
    _rejected(r, 422, "actual_date_in_future", "9.1")
    batch_b = demo.shipment_b["batches"][0]["order_delivery_id"]
    r = client.patch(
        f"/shipments/{demo.shipment_b['id']}",
        json={"batches": [{"order_delivery_id": batch_b, "delivered_on": "2026-06-01"}]},
    )
    _rejected(r, 422, "delivery_date_not_d_group", "8.8")
    # 10–11
    event = {"event_type": "accepted", "occurred_on": "2026-06-19"}
    r = client.post("/delivery-events", json={**event, "order_delivery_id": demo.batches[0]})
    _rejected(r, 422, "delivery_steps_out_of_order", "8.11")
    r = client.post("/delivery-events", json={**event, "order_delivery_id": demo.batches[1]})
    _rejected(r, 409, "duplicate")

    assert demo.view() == demo.initial  # 验收做完，数据与开始时相同


def test_demo_facts_satisfy_the_rules(client, session, demo):
    """空的修改会重新检查整条记录：演示数据直接写库，没有经过服务层的检查。"""
    checked = 0
    for path, model in [
        ("production-orders", m.ProductionOrder),
        ("shipments", m.Shipment),
        ("delivery-events", m.DeliveryEvent),
        ("payment-requests", m.PaymentRequest),
        ("receipts", m.PaymentReceipt),
    ]:
        for id in session.scalars(select(model.id)).all():
            r = client.patch(f"/{path}/{id}", json={})
            assert r.status_code == 200, r.text
            checked += 1
    assert checked == 1 + 2 + 3 + 7 + 5
    assert demo.view() == demo.initial


def test_v14_acceptance_steps(client, demo):
    """V1.4 的步骤 1–9：版本检查与审计。步骤 10 是 test_concurrency.py。"""

    def allocated(amount: int) -> dict:
        allocation = {"order_payment_node_id": demo.balance, "amount": amount}
        return {"amount": amount, "allocations": [allocation]}

    # 1–2
    body = {"customer_id": demo.customer_a, "received_on": "2026-10-10", "currency": "USD"}
    r = client.post("/receipts", json={**body, **allocated(5000)})
    assert (r.status_code, r.json()["version"]) == (201, 1)
    rid = r.json()["id"]
    url = f"/receipts/{rid}"
    r = client.patch(url, params={"version": 1, "reason": "补流水号"}, json={"bank_ref": "TT-001"})
    assert (r.status_code, r.json()["version"]) == (200, 2)
    # 3：旧数据上的修改被拒绝
    r = client.patch(url, params={"version": 1}, json={"bank_ref": "TT-002"})
    _rejected(r, 409, "version_conflict", "9.4")
    assert (r.json()["current"]["version"], r.json()["current"]["bank_ref"]) == (2, "TT-001")
    # 4–5
    r = client.patch(url, params={"version": 2}, json=allocated(4000))
    assert (r.status_code, r.json()["version"]) == (200, 3)
    r = client.patch(url, json={"bank_ref": "TT-003"})
    assert (r.status_code, r.json()["version"]) == (200, 4)
    # 6–7
    _rejected(client.delete(url, params={"version": 3}), 409, "version_conflict", "9.4")
    assert client.delete(url, params={"version": 4, "reason": "重复登记"}).status_code == 204
    # 8
    params = {"table": "payment_receipt", "id": rid}
    page = client.get("/audit/operations", params=params).json()
    assert page["total"] == 5
    assert [op["reason"] for op in page["items"]] == ["重复登记", None, None, "补流水号", None]
    delete, overwrite, amount, *_ = page["items"]
    assert overwrite["changes"][0]["changed"]["bank_ref"] == {"before": "TT-001", "after": "TT-003"}
    for op in (delete, amount):
        tables = {c["table_name"] for c in op["changes"]}
        assert tables == {"payment_receipt", "receipt_allocation"}
    # 9
    assert demo.view() == demo.initial
