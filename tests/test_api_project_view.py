"""项目全貌、合同详情、订单详情：用演示项目断言结构与节点的应收、已收、未收（验收步骤 1、2）。"""

from collections import Counter

import builders as b
import pytest
from sqlalchemy import event, select

from sales_ops.ledger import models as m
from sales_ops.ledger import queries
from sales_ops.ledger.demo import DEMO_PROJECT_CODE, seed_demo


@pytest.fixture
def demo_id(session) -> int:
    seed_demo(session)
    return session.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE))


def _keys(value, found: Counter) -> Counter:
    """JSON 中出现过的全部键。"""
    if isinstance(value, dict):
        for k, v in value.items():
            found[k] += 1
            _keys(v, found)
    elif isinstance(value, list):
        for v in value:
            _keys(v, found)
    return found


def test_project_list_finds_demo(client, demo_id):
    page = client.get("/projects", params={"q": "DEMO"}).json()
    assert [p["id"] for p in page["items"]] == [demo_id]


def test_project_view_payment_nodes(client, demo_id):
    r = client.get(f"/projects/{demo_id}")
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["code"] == DEMO_PROJECT_CODE
    assert len(view["contracts"]) == 2 and len(view["orders"]) == 2

    # 与 V1.2 验收步骤 5a 一致；金额是字符串
    nodes = [
        (o["order_no"], n["seq"], n["receivable"], n["received"], n["outstanding"])
        for o in view["orders"]
        for n in o["payment_nodes"]
    ]
    assert nodes == [
        ("PO-AND-0001", 1, "28800.00", "28800.00", "0.00"),
        ("PO-AND-0001", 2, "22800.00", "22800.00", "0.00"),
        ("PO-AND-0001", 3, "34800.00", "34800.00", "0.00"),
        ("PO-AND-0001", 4, "9600.00", "0.00", "9600.00"),
        (None, 1, "6000.00", "6000.00", "0.00"),
        (None, 2, "14000.00", "14000.00", "0.00"),
    ]
    advance, *_, balance = view["orders"][0]["payment_nodes"]
    assert [(a["received_on"], a["amount"]) for a in advance["allocations"]] == [
        ("2026-03-12", "20000.00"),
        ("2026-03-18", "8800.00"),
    ]
    assert [p["requested_on"] for p in balance["payment_requests"]] == ["2026-08-12", "2026-09-15"]


def test_project_view_facts_hang_under_their_owner(client, demo_id):
    view = client.get(f"/projects/{demo_id}").json()
    order_a = view["orders"][0]
    assert order_a["customer"]["name"].startswith("Andina")
    batch1, batch2 = order_a["deliveries"]
    assert batch1["shipment"]["shipment_no"] == batch2["shipment"]["shipment_no"] == "SHP-2026-0001"
    assert [e["event_type"] for e in batch1["delivery_events"]] == ["installed"]
    assert [e["event_type"] for e in batch2["delivery_events"]] == ["installed", "accepted"]
    assert len(batch2["lines"]) == 3
    # 嵌套的请款、交付事件可以据此修改，带版本号；只作引用的出运不带
    requests = [p for n in order_a["payment_nodes"] for p in n["payment_requests"]]
    assert {x["version"] for x in [*requests, *batch2["delivery_events"]]} == {1}
    assert "version" not in batch2["shipment"]

    (po,) = view["production_orders"]
    assert po["production_no"] == "PRD-2026-0001"
    assert sorted(len(line["allocations"]) for line in po["lines"]) == [3, 3]
    assert [len(x["batches"]) for x in view["shipments"]] == [2, 1]


def test_project_view_has_no_internal_columns(client, demo_id):
    keys = _keys(client.get(f"/projects/{demo_id}").json(), Counter())
    assert "created_at" not in keys
    view = client.get(f"/projects/{demo_id}").json()
    contract_line = view["contracts"][0]["deliveries"][0]["lines"][0]
    order_line = view["orders"][0]["deliveries"][0]["lines"][0]
    assert set(contract_line) == {"id", "contract_item_id", "quantity"}
    assert set(order_line) == {"id", "order_item_id", "quantity"}


def test_contract_detail_versions_and_changes(client, demo_id):
    view = client.get(f"/projects/{demo_id}").json()
    contract_a = view["contracts"][0]
    detail = client.get(f"/contracts/{contract_a['id']}").json()
    assert detail == contract_a  # 与全貌中相同

    v1, v2 = detail["versions"]
    assert (v1["version_no"], v2["version_no"]) == (1, 2)
    assert v1["changes"] == []
    assert Counter(c["change_type"] for c in v2["changes"]) == {"modified": 3, "added": 2}
    meter_change = next(c for c in v2["changes"] if c["table_name"] == "contract_item")
    assert (meter_change["before"]["quantity"], meter_change["after"]["quantity"]) == (
        "1000",
        "1200",
    )
    assert [t["applies_to"] for t in detail["payment_terms"]] == [
        "each_order",
        "each_batch",
        "one_batch",
    ]


def test_order_detail_matches_project_view(client, demo_id):
    view = client.get(f"/projects/{demo_id}").json()
    for order in view["orders"]:
        assert client.get(f"/orders/{order['id']}").json() == order


def test_not_found(client):
    for path in ("/projects/0", "/contracts/0", "/orders/0"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_project_view_query_count_does_not_grow_with_rows(session, demo_id):
    """按层批量查询：演示项目（几十行）与空项目的查询次数相同。"""
    statements = []

    def count(*args) -> None:
        statements.append(1)

    connection = session.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        queries.get_project(session, demo_id)
        with_data = len(statements)
        empty_project = b.project(session).id
        statements.clear()
        queries.get_project(session, empty_project)
        empty = len(statements)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert with_data == empty
