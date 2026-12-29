"""版本检查（规则 9.4）：带了版本号而不符就拒绝，不带就直接覆盖；聚合有实际改动时版本号加 1。"""

import inspect

import pytest
from resources import SAMPLES
from sqlalchemy import text

from sales_ops.ledger import services


@pytest.fixture(params=SAMPLES)
def sample(request, session):
    return SAMPLES[request.param](session)


@pytest.fixture
def created(client, sample) -> dict:
    r = client.post(sample.path, json=sample.create)
    assert r.status_code == 201, r.text
    assert r.json()["version"] == 1
    return r.json()


def _version(session, sample, id: int) -> int | None:
    """数据库中的版本号；记录不存在时为 None。"""
    return session.scalar(text(f"SELECT version FROM {sample.table} WHERE id = :id"), {"id": id})


def _conflict(r, current: dict) -> None:
    assert r.status_code == 409, r.text
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert (body["code"], body["rule"]) == ("version_conflict", "9.4")
    assert body["current"] == current


def test_stale_version_is_rejected_with_current_record(client, session, sample, created):
    url = f"{sample.path}/{created['id']}"
    r = client.patch(url, params={"version": 1}, json=sample.change)
    assert r.status_code == 200, r.text
    current = r.json()
    assert current == {**created, **sample.change, "version": 2}

    _conflict(client.patch(url, params={"version": 1}, json=sample.change), current)
    _conflict(client.patch(url, params={"version": 3}, json=sample.change), current)
    _conflict(client.delete(url, params={"version": 1}), current)
    assert _version(session, sample, created["id"]) == 2

    assert client.delete(url, params={"version": 2}).status_code == 204
    assert _version(session, sample, created["id"]) is None
    r = client.patch(url, params={"version": 2}, json=sample.change)
    assert (r.status_code, r.json()["code"]) == (404, "not_found")


def test_without_version_overwrites_and_invalidates_old_versions(client, session, sample, created):
    url = f"{sample.path}/{created['id']}"
    current = client.patch(url, json=sample.change).json()
    assert current["version"] == 2
    _conflict(client.patch(url, params={"version": 1}, json=sample.change), current)
    assert client.delete(url).status_code == 204
    assert _version(session, sample, created["id"]) is None


def test_no_actual_change_keeps_version(client, sample, created):
    """空的修改、传了相同的值：照常返回，版本号不变。"""
    url = f"{sample.path}/{created['id']}"
    field = next(iter(sample.change))
    for body in ({}, {field: created[field]}):
        r = client.patch(url, params={"version": 1}, json=body)
        assert (r.status_code, r.json()) == (200, created)


def test_same_children_keep_version(client, session):
    """整体替换成一样的子记录，也不算改动。"""
    s = SAMPLES["payment_receipt"](session)
    created = client.post(s.path, json=s.create).json()
    r = client.patch(
        f"{s.path}/{created['id']}", json={"allocations": s.create["allocations"], "amount": 30}
    )
    assert r.json() == created


def test_changing_only_children_adds_one(client, session):
    receipt = SAMPLES["payment_receipt"](session)
    created = client.post(receipt.path, json=receipt.create).json()
    first, second = receipt.create["allocations"]
    swapped = [{**first, "amount": "20"}, {**second, "amount": "10"}]
    out = client.patch(f"{receipt.path}/{created['id']}", json={"allocations": swapped}).json()
    assert out["version"] == 2


def test_several_flushes_add_one(client, session):
    """生产订单同时改根、去掉一行、加一行：中途要多次 flush，版本号只加 1。"""
    order = SAMPLES["production_order"](session)
    created = client.post(order.path, json=order.create).json()
    kept, removed = created["lines"]
    old, new = order.create["lines"]
    body = {**order.change, "lines": [{**old, "id": kept["id"]}, {**new, "spec_note": "新增"}]}
    out = client.patch(f"{order.path}/{created['id']}", json=body).json()
    assert out["version"] == 2
    assert removed["id"] not in [line["id"] for line in out["lines"]]


def test_without_version_rules_still_apply(client, session):
    receipt = SAMPLES["payment_receipt"](session)
    created = client.post(receipt.path, json=receipt.create).json()
    r = client.patch(f"{receipt.path}/{created['id']}", json={"amount": "31"})
    assert r.json()["code"] == "receipt_not_fully_allocated"
    assert client.get(f"{receipt.path}/{created['id']}").json() == created


def test_expected_version_has_no_default():
    """调用方必须写出来：漏写时调用就报错，不会悄悄变成直接覆盖。"""
    functions = [
        f
        for name, f in inspect.getmembers(services, inspect.isfunction)
        if name.startswith(("update_", "delete_"))
    ]
    assert len(functions) == 2 * len(SAMPLES)
    for f in functions:
        parameter = inspect.signature(f).parameters["expected_version"]
        assert parameter.default is parameter.empty, f.__name__
        assert parameter.kind is parameter.KEYWORD_ONLY, f.__name__


def test_version_must_be_positive_integer(client, sample):
    r = client.patch(f"{sample.path}/1", params={"version": 0}, json={})
    assert r.json()["errors"][0]["loc"] == ["query", "version"]
