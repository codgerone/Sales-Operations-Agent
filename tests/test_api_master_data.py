"""代码表、项目、客户、产品的接口：查询、新建、修改（PATCH 语义）、删除，以及错误代码。"""

import builders as b
import pytest

from sales_ops.ledger import services
from sales_ops.ledger.errors import Duplicate, NotFound, ReferenceNotFound, StillReferenced
from sales_ops.ledger.schemas import CustomerCreate, CustomerUpdate, ProjectCreate

INTERNAL = {"created_at"}


def _ok(r, status: int = 200) -> dict:
    assert r.status_code == status, r.text
    return r.json()


def _code(r, status: int) -> str:
    assert r.status_code == status, r.text
    return r.json()["code"]


# ---------- 代码表 ----------


def test_countries_and_currencies(client):
    page = _ok(client.get("/countries", params={"q": "秘鲁"}))
    assert page == {"items": [{"code": "PER", "name_zh": "秘鲁", "name_en": "Peru"}], "total": 1}
    page = _ok(client.get("/currencies", params={"q": "usd"}))
    assert page["items"] == [{"code": "USD", "name_zh": "美元"}]


def test_pagination(client):
    first = _ok(client.get("/countries", params={"limit": 2}))
    second = _ok(client.get("/countries", params={"limit": 2, "offset": 2}))
    assert len(first["items"]) == 2 and first["total"] > 200
    assert first["items"][1]["code"] < second["items"][0]["code"]
    assert _code(client.get("/countries", params={"limit": 101}), 422) == "validation_error"
    assert _code(client.get("/countries", params={"offset": -1}), 422) == "validation_error"


def test_like_wildcards_are_literal(client, session):
    b.project(session, code="P_1", name="下划线")
    b.project(session, code="PX1", name="不该匹配")
    page = _ok(client.get("/projects", params={"q": "P_1"}))
    assert [p["code"] for p in page["items"]] == ["P_1"]


# ---------- 项目 ----------


def test_project_create_update_delete(client):
    created = _ok(client.post("/projects", json={"code": " NEW-1 ", "name": "新项目"}), 201)
    assert created == {
        "id": created["id"],
        "version": 1,
        "code": "NEW-1",
        "name": "新项目",
        "awaiting": None,
    }

    pid = created["id"]
    updated = _ok(client.patch(f"/projects/{pid}", json={"awaiting": "order"}))
    assert updated["awaiting"] == "order" and updated["name"] == "新项目"
    updated = _ok(client.patch(f"/projects/{pid}", json={"awaiting": None}))
    assert updated["awaiting"] is None

    assert client.delete(f"/projects/{pid}").status_code == 204
    assert _code(client.patch(f"/projects/{pid}", json={"name": "x"}), 404) == "not_found"
    assert _code(client.delete(f"/projects/{pid}"), 404) == "not_found"


def test_project_duplicate_code(client, session):
    b.project(session, code="DUP-01")
    r = client.post("/projects", json={"code": "DUP-01", "name": "x"})
    assert _code(r, 409) == "duplicate"
    assert r.json()["constraint"] == "uq_project_code"


def test_project_invalid_input(client):
    assert (
        _code(client.post("/projects", json={"code": "  ", "name": "x"}), 422) == "validation_error"
    )
    r = client.post("/projects", json={"code": "A", "name": "x", "awaiting": "invoice"})
    assert [e["loc"] for e in r.json()["errors"]] == [["body", "awaiting"]]


def test_project_with_contract_cannot_be_deleted(client, session):
    c = b.contract(session)
    r = client.delete(f"/projects/{c.project_id}")
    assert _code(r, 409) == "still_referenced"
    assert r.json()["detail"] == "仍被合同引用，不能删除"


# ---------- 客户（验收步骤 3–6） ----------


def test_customer_unknown_country(client):
    r = client.post("/customers", json={"name": "X", "country": "XXX"})
    assert _code(r, 422) == "reference_not_found"
    assert r.json()["errors"][0]["loc"] == ["body", "country"]


def test_customer_rejects_unknown_field(client):
    r = client.post("/customers", json={"id": 1, "name": "X", "country": "PER"})
    assert _code(r, 422) == "validation_error"
    assert [e["loc"] for e in r.json()["errors"]] == [["body", "id"]]


def test_customer_country_must_be_three_upper_letters(client):
    r = client.post("/customers", json={"name": "X", "country": "pe"})
    assert _code(r, 422) == "validation_error"


def test_customer_patch_semantics(client):
    created = _ok(
        client.post("/customers", json={"name": "Nuevo S.A.", "country": "PER", "tax_id": "T-1"}),
        201,
    )
    assert set(created) == {"id", "version", "name", "country", "tax_id"}
    cid = created["id"]

    # 传 null：清空；没传：不变
    _ok(client.patch(f"/customers/{cid}", json={"tax_id": None}))
    loaded = _ok(client.get(f"/customers/{cid}"))
    assert loaded == {
        "id": cid,
        "version": 2,
        "name": "Nuevo S.A.",
        "country": "PER",
        "tax_id": None,
    }

    # 非空字段传 null：在接口层拒绝
    r = client.patch(f"/customers/{cid}", json={"name": None})
    assert _code(r, 422) == "validation_error"
    assert _code(client.patch(f"/customers/{cid}", json={"country": "XXX"}), 422) == (
        "reference_not_found"
    )
    assert _ok(client.get(f"/customers/{cid}"))["name"] == "Nuevo S.A."


def test_customer_delete(client, session):
    cid = _ok(client.post("/customers", json={"name": "X", "country": "PER"}), 201)["id"]
    assert client.delete(f"/customers/{cid}").status_code == 204
    assert _code(client.get(f"/customers/{cid}"), 404) == "not_found"

    referenced = b.contract(session).customer_id
    assert _code(client.delete(f"/customers/{referenced}"), 409) == "still_referenced"


def test_customer_list_filters(client, session):
    b.customer(session, name="Filtro Uno", country="CHL")
    b.customer(session, name="Filtro Dos", country="PER")
    page = _ok(client.get("/customers", params={"q": "filtro", "country": "CHL"}))
    assert [c["name"] for c in page["items"]] == ["Filtro Uno"] and page["total"] == 1


# ---------- 产品 ----------


def test_product_crud_and_filters(client, session):
    created = _ok(
        client.post("/products", json={"model": "ZX-9", "name": "测试表", "product_type": "goods"}),
        201,
    )
    pid = created["id"]
    assert (
        _code(
            client.post("/products", json={"model": "ZX-9", "name": "x", "product_type": "goods"}),
            409,
        )
        == "duplicate"
    )
    assert (
        _code(
            client.post("/products", json={"model": "ZX-8", "name": "x", "product_type": "food"}),
            422,
        )
        == "validation_error"
    )

    _ok(client.patch(f"/products/{pid}", json={"product_type": "software"}))
    page = _ok(client.get("/products", params={"q": "zx-", "product_type": "software"}))
    assert [p["model"] for p in page["items"]] == ["ZX-9"]
    assert _code(client.get("/products", params={"product_type": "food"}), 422) == (
        "validation_error"
    )

    c = b.contract(session)
    used = b.contract_item(session, c).product_id
    assert _code(client.delete(f"/products/{used}"), 409) == "still_referenced"
    assert client.delete(f"/products/{pid}").status_code == 204


# ---------- 服务层：不经过 HTTP，错误同样可区分 ----------


def test_services_raise_ledger_errors(session):
    with pytest.raises(ReferenceNotFound) as exc:
        services.create_customer(session, CustomerCreate(name="X", country="XXX"))
    assert exc.value.field == ("country",)

    with pytest.raises(NotFound):
        services.update_customer(session, 0, CustomerUpdate(name="Y"), expected_version=None)

    referenced = b.contract(session).customer_id
    with pytest.raises(StillReferenced) as exc:
        services.delete_customer(session, referenced, expected_version=None)
    assert exc.value.constraint == "fk_contract_customer_id_customer"


def test_services_duplicate(session):
    b.project(session, code="S-DUP")
    with pytest.raises(Duplicate):
        services.create_project(session, ProjectCreate(code="S-DUP", name="x"))
