"""接口层的约定：错误响应格式（RFC 9457）、数据库错误的转换、"今天"按业务时区取、serve 命令。

这里用测试专用的路由触发各类错误；各资源的接口在各自的测试文件中。
"""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import builders as b
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from sales_ops import cli
from sales_ops.api.deps import SessionDep, get_today
from sales_ops.api.errors import ERROR_CODES
from sales_ops.config import Settings
from sales_ops.ledger.errors import RULES, NotFound, ReferenceNotFound, RuleViolation


class ProbeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal


@pytest.fixture
def probe(app, session):
    """测试专用路由：触发请求校验、业务异常与数据库约束错误。"""

    @app.post("/_probe/validate")
    def validate(body: ProbeBody) -> dict:
        return {"amount": body.amount}

    @app.get("/_probe/ledger/{kind}")
    def ledger_error(kind: str) -> None:
        raise {
            "not_found": NotFound("customer", 42),
            "reference": ReferenceNotFound(("country",), "country", "XXX"),
            "rule": RuleViolation("receipt_customer_mismatch", "7.8", "分给了别的客户的节点"),
        }[kind]

    @app.post("/_probe/sql")
    def write_sql(body: dict, s: SessionDep) -> None:
        s.execute(text(body["sql"]), body.get("params", {}))
        s.commit()

    @app.delete("/_probe/sql")
    def delete_sql(s: SessionDep, sql: str, id: int) -> None:
        s.execute(text(sql), {"id": id})
        s.commit()

    @app.get("/_probe/crash")
    def crash() -> None:
        raise RuntimeError("SELECT secret FROM internal")

    @app.get("/_probe/disconnected")
    def disconnected() -> None:
        raise OperationalError("SELECT secret", {}, Exception("server closed the connection"))

    return app


def _problem(r, status: int, code: str) -> dict:
    assert r.status_code == status, r.text
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["status"] == status and body["code"] == code
    assert body["title"] and body["detail"]
    assert "type" not in body
    return body


def test_validation_error_points_to_field(client, probe):
    body = _problem(
        client.post("/_probe/validate", json={"amount": "x", "id": 1}), 422, "validation_error"
    )
    assert body["title"] == "Unprocessable Content"
    locs = {tuple(e["loc"]): e["type"] for e in body["errors"]}
    assert locs == {("body", "amount"): "decimal_parsing", ("body", "id"): "extra_forbidden"}


def test_decimal_is_returned_as_string(client, probe):
    r = client.post("/_probe/validate", json={"amount": 12.5})
    assert r.json() == {"amount": "12.5"}


def test_ledger_errors(client, probe):
    _problem(client.get("/_probe/ledger/not_found"), 404, "not_found")
    body = _problem(client.get("/_probe/ledger/reference"), 422, "reference_not_found")
    assert body["errors"][0]["loc"] == ["body", "country"]
    body = _problem(client.get("/_probe/ledger/rule"), 422, "receipt_customer_mismatch")
    assert body["rule"] == "7.8"


def test_unique_violation_is_duplicate(client, probe, session):
    b.project(session, code="DUP-1")
    sql = "INSERT INTO project (code, name) VALUES ('DUP-1', 'x')"
    body = _problem(client.post("/_probe/sql", json={"sql": sql}), 409, "duplicate")
    assert body["constraint"] == "uq_project_code"
    assert body["detail"] == "项目编号已存在"
    assert "INSERT" not in str(body)


def test_foreign_key_on_write_is_constraint_violation(client, probe):
    sql = "INSERT INTO customer (name, country) VALUES ('x', 'XXX')"
    body = _problem(client.post("/_probe/sql", json={"sql": sql}), 422, "constraint_violation")
    assert body["constraint"] == "fk_customer_country_country"


def test_check_and_not_null_are_constraint_violation(client, probe):
    sql = "INSERT INTO product (model, name, product_type) VALUES ('M', 'x', 'food')"
    body = _problem(client.post("/_probe/sql", json={"sql": sql}), 422, "constraint_violation")
    assert body["constraint"] == "ck_product_product_type_enum"
    sql = "INSERT INTO customer (name, country) VALUES (NULL, 'PER')"
    body = _problem(client.post("/_probe/sql", json={"sql": sql}), 422, "constraint_violation")
    assert body["constraint"] == "customer.name"


def test_delete_still_referenced(client, probe, session):
    """RESTRICT（23001）与 NO ACTION（23503）的外键，删除时都是"仍被引用"。"""
    c = b.contract(session)
    r = client.delete(
        "/_probe/sql", params={"sql": "DELETE FROM customer WHERE id = :id", "id": c.customer_id}
    )
    body = _problem(r, 409, "still_referenced")
    assert body["constraint"] == "fk_contract_customer_id_customer"
    assert body["detail"] == "仍被合同引用，不能删除"

    item = b.contract_item(session, c)
    d = b.contract_delivery(session, c)
    b.contract_delivery_line(session, c, d, item)
    r = client.delete(
        "/_probe/sql", params={"sql": "DELETE FROM contract_version WHERE id = :id", "id": c.v1.id}
    )
    assert _problem(r, 409, "still_referenced")["constraint"].startswith("fk_contract_")


def test_failed_request_does_not_poison_next_request(client, probe, session):
    sql = "INSERT INTO customer (name, country) VALUES ('x', 'XXX')"
    assert client.post("/_probe/sql", json={"sql": sql}).status_code == 422
    sql = "INSERT INTO customer (name, country) VALUES ('ok', 'PER')"
    assert client.post("/_probe/sql", json={"sql": sql}).status_code == 200
    assert session.scalar(text("SELECT count(*) FROM customer WHERE name = 'ok'")) == 1


def test_unknown_path_and_method(client):
    _problem(client.get("/nothing-here"), 404, "not_found")
    r = client.put("/docs")
    _problem(r, 405, "method_not_allowed")
    assert "GET" in r.headers["allow"]


def test_unexpected_error_is_500_without_details(probe):
    with TestClient(probe, raise_server_exceptions=False) as c:
        body = _problem(c.get("/_probe/crash"), 500, "internal_error")
        assert "secret" not in str(body)
        # 不是等锁超时、死锁的数据库故障：不能说成"稍后重试"的 busy
        body = _problem(c.get("/_probe/disconnected"), 500, "internal_error")
        assert "secret" not in str(body)


def test_api_docs_page(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"].startswith("Sales Operations Agent")


# ---------- 时间 ----------


def test_today_uses_business_timezone():
    """相差 25 小时的两个时区，任何时刻的日期都不同：get_today 用的是配置的时区，不是服务器时区。"""

    def today_in(zone: str):
        return get_today(
            SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(timezone=ZoneInfo(zone))))
        )

    east, west = today_in("Pacific/Kiritimati"), today_in("Pacific/Pago_Pago")
    assert east != west
    assert east == datetime.now(ZoneInfo("Pacific/Kiritimati")).date()


def test_business_timezone_setting(monkeypatch):
    monkeypatch.delenv("BUSINESS_TIMEZONE", raising=False)
    assert Settings(database_url="x", _env_file=None).business_timezone == "Asia/Shanghai"
    with pytest.raises(ValidationError, match="business_timezone"):
        Settings(database_url="x", business_timezone="Mars/Base", _env_file=None)


# ---------- serve ----------


def test_serve_starts_on_localhost_after_checks(engine, test_database_url, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", test_database_url)
    monkeypatch.setattr(cli, "Settings", lambda: Settings(_env_file=None))
    started = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: started.update(app=app, **kw))

    assert cli.main(["serve", "--port", "8123"]) == cli.EXIT_OK
    assert started["host"] == "127.0.0.1" and started["port"] == 8123
    assert "http://127.0.0.1:8123/docs" in capsys.readouterr().out


def test_serve_refuses_when_database_unreachable(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/nothing")
    monkeypatch.setattr(cli, "Settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **kw: pytest.fail("不应启动"))
    assert cli.main(["serve"]) == cli.EXIT_DB_UNREACHABLE


# ---------- API 文档中的错误响应 ----------


def test_docs_describe_errors_as_problem_json(client):
    """文档中每个错误响应都是 application/problem+json 的 Problem，不再是 FastAPI 默认的格式。"""
    schema = client.get("/openapi.json").json()
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            errors = {s: r for s, r in operation["responses"].items() if s[0] in "45"}
            assert "422" in errors, (method, path)
            for status, response in errors.items():
                assert set(response["content"]) == {"application/problem+json"}, (method, path)
                content = response["content"]["application/problem+json"]
                assert content["schema"] == {"$ref": "#/components/schemas/Problem"}
                for code, example in content["examples"].items():
                    assert example["value"]["code"] == code
                    assert example["value"]["status"] == int(status)


def test_docs_list_possible_error_codes(client):
    operations = client.get("/openapi.json").json()["paths"]["/customers/{id}"]
    responses = operations["delete"]["responses"]
    assert set(responses) == {"204", "404", "409", "422", "503"}
    assert "`still_referenced`" in responses["409"]["description"]
    assert "`reference_not_found`" in operations["patch"]["responses"]["422"]["description"]


def test_docs_cover_every_rule(client):
    """服务层的每个规则错误代码都写进了文档，且至少有一个接口列出它。"""
    listed = {
        code
        for operations in client.get("/openapi.json").json()["paths"].values()
        for operation in operations.values()
        for response in operation["responses"].values()
        for content in response.get("content", {}).values()
        for code in content.get("examples", {})
    }
    for code, rule in RULES.items():
        assert ERROR_CODES[code][2]["rule"] == rule
        assert code in listed
