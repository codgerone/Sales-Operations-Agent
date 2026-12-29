"""两个请求同时到达：版本检查、闸门锁、等锁超时与死锁。

- 每个"请求"是一个独立的连接、独立的事务，真实提交，用单独的库 <库名>_concurrency_test。
- 每条由闸门守住的规则两个测试：去掉闸门锁，两个请求都通过、规则被破坏；
  有闸门锁，第二个请求等待，第一个提交后被规则拒绝。
- 被挡住的请求放在另一个线程里；"它确实在等"由数据库回答（pg_blocking_pids），不靠 sleep 猜。
"""

import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from itertools import count
from queue import Queue
from typing import Any

import builders as b
import pytest
from conftest import TODAY
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from sales_ops import db
from sales_ops.api.app import create_app
from sales_ops.config import Settings
from sales_ops.db import create_engine_from
from sales_ops.ledger import models as m
from sales_ops.ledger import services
from sales_ops.ledger.audit import skip_audit
from sales_ops.ledger.errors import Busy, RuleViolation, VersionConflict
from sales_ops.ledger.schemas import (
    CustomerUpdate,
    DeliveryEventCreate,
    DeliveryEventUpdate,
    PaymentRequestCreate,
    ProductionOrderCreate,
    ProductionOrderUpdate,
    ReceiptCreate,
    ReceiptUpdate,
    ShipmentCreate,
    ShipmentUpdate,
)

Request = Callable[[Session], Any]
_no = count(1)


@pytest.fixture(scope="module")
def engine(concurrency_database_url: str) -> Iterator[Engine]:
    engine = create_engine_from(concurrency_database_url)
    yield engine
    engine.dispose()


def _open(engine: Engine) -> Session:
    """一个请求的会话：独立的连接与事务。"""
    s = Session(engine, expire_on_commit=False)
    skip_audit(s)
    return s


@pytest.fixture
def setup(engine: Engine) -> Iterator[Session]:
    """准备数据用的会话；调用方提交后，其他连接才看得到。"""
    with _open(engine) as s:
        yield s


def _pid(s: Session) -> int:
    return s.scalar(select(func.pg_backend_pid()))


def _wait_until_blocked(engine: Engine, pid: int, by: int) -> None:
    """等到连接 pid 确实被连接 by 的锁挡住。"""
    deadline = time.monotonic() + db.LOCK_TIMEOUT_SECONDS - 1
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        while time.monotonic() < deadline:
            blockers = conn.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pid})
            if by in blockers:
                return
            time.sleep(0.01)
    pytest.fail("第二个请求没有等待第一个请求的锁")


def _overlap(engine: Engine, first: Request, second: Request) -> Any:
    """第一个请求写入但未提交时，第二个请求到达；确认它在等之后，第一个才提交。

    返回第二个请求的结果；它被拒绝时抛出那个错误。
    """
    pids: Queue[int] = Queue()

    def run_second() -> Any:
        with _open(engine) as s:
            pids.put(_pid(s))
            out = second(s)
            s.commit()
            return out

    with ThreadPoolExecutor(1) as pool:
        with _open(engine) as s:
            first(s)
            future: Future = pool.submit(run_second)
            _wait_until_blocked(engine, pids.get(timeout=5), by=_pid(s))
            assert not future.done()
            s.commit()
        return future.result(timeout=10)


# ---------- 由闸门守住的规则 ----------


@dataclass(frozen=True)
class Race:
    """两个请求单独看都合规，合起来违反规则。"""

    first: Request
    second: Request
    code: str
    broken: Callable[[Session], bool]  # 数据库中的数据违反了规则


def _create_receipt(o: m.CustomerOrder, node: int, amount: int) -> Request:
    data = ReceiptCreate(
        customer_id=o.customer_id,
        received_on=date(2026, 5, 1),
        currency="USD",
        amount=amount,
        allocations=[{"order_payment_node_id": node, "amount": amount}],
    )
    return lambda s: services.create_receipt(s, data, today=TODAY)


def _over_received(node: int) -> Callable[[Session], bool]:
    total = select(func.sum(m.ReceiptAllocation.amount)).filter_by(order_payment_node_id=node)
    return lambda s: s.scalar(total) > s.get(m.OrderPaymentNode, node).amount


def two_receipts_to_one_node(s: Session) -> Race:
    """7.13：应收 100，两笔到账各分 60。"""
    o = b.order(s)
    node = b.order_payment_node(s, o, amount=100).id
    request = _create_receipt(o, node, 60)
    return Race(request, request, "node_over_received", _over_received(node))


def new_receipt_and_changed_receipt(s: Session) -> Race:
    """7.13：应收 100，登记一笔 60；同时把已有的一笔从 10 改成 60。"""
    o = b.order(s)
    node = b.order_payment_node(s, o, amount=100).id
    existing = _create_receipt(o, node, 10)(s).id
    change = ReceiptUpdate(amount=60, allocations=[{"order_payment_node_id": node, "amount": 60}])
    return Race(
        _create_receipt(o, node, 60),
        lambda s: services.update_receipt(s, existing, change, today=TODAY, expected_version=1),
        "node_over_received",
        _over_received(node),
    )


def _event_before_shipment(batch: int) -> Callable[[Session], bool]:
    shipped = (
        select(func.greatest(m.Shipment.shipped_on, m.Shipment.arrived_on))
        .join(m.ShipmentBatch, m.ShipmentBatch.shipment_id == m.Shipment.id)
        .where(m.ShipmentBatch.order_delivery_id == batch)
    )
    event = select(m.DeliveryEvent.occurred_on).filter_by(order_delivery_id=batch)
    return lambda s: s.scalar(event) < s.scalar(shipped)


def new_shipment_and_new_event(s: Session) -> Race:
    """8.11：登记出运，06-10 交出；同时登记同一批的验收，06-01。"""
    o = b.order(s)
    batch = b.order_delivery(s, o).id
    shipment = ShipmentCreate(
        project_id=o.project_id,
        shipment_no=f"RACE-{next(_no)}",
        shipped_on=date(2026, 6, 10),
        batches=[{"order_delivery_id": batch}],
    )
    event = DeliveryEventCreate(
        order_delivery_id=batch, event_type="accepted", occurred_on=date(2026, 6, 1)
    )
    return Race(
        lambda s: services.create_shipment(s, shipment, today=TODAY),
        lambda s: services.create_delivery_event(s, event, today=TODAY),
        "delivery_steps_out_of_order",
        _event_before_shipment(batch),
    )


def changed_shipment_and_changed_event(s: Session) -> Race:
    """8.11：把到港日改到 06-10；同时把同一批的安装完成日从 06-20 改到 06-05。"""
    o = b.order(s)
    d = b.order_delivery(s, o)
    shipment = b.shipment(
        s, project_id=o.project_id, shipment_no=f"RACE-{next(_no)}", shipped_on=date(2026, 6, 1)
    )
    b.shipment_batch(s, shipment, d)
    event = b.delivery_event(s, d, event_type="installed", occurred_on=date(2026, 6, 20))
    arrived = ShipmentUpdate(arrived_on=date(2026, 6, 10))
    installed = DeliveryEventUpdate(occurred_on=date(2026, 6, 5))
    return Race(
        lambda s: services.update_shipment(
            s, shipment.id, arrived, today=TODAY, expected_version=1
        ),
        lambda s: services.update_delivery_event(
            s, event.id, installed, today=TODAY, expected_version=1
        ),
        "delivery_steps_out_of_order",
        _event_before_shipment(d.id),
    )


def _create_production_order(project: int, product: int, line: int, quantity: int) -> Request:
    allocation = {"order_delivery_line_id": line, "quantity": quantity}
    data = ProductionOrderCreate(
        project_id=project,
        production_no=f"RACE-{next(_no)}",
        issued_on=date(2026, 3, 1),
        lines=[{"product_id": product, "quantity": quantity, "allocations": [allocation]}],
    )
    return lambda s: services.create_production_order(s, data, today=TODAY)


def _over_produced(line: int) -> Callable[[Session], bool]:
    total = select(func.sum(m.ProductionAllocation.quantity)).filter_by(order_delivery_line_id=line)
    return lambda s: s.scalar(total) > s.get(m.OrderDeliveryLine, line).quantity


def two_production_orders_for_one_batch_line(s: Session) -> Race:
    """8.13：订单要 10，两张生产订单各排 6。"""
    o = b.order(s)
    item = b.order_item(s, o)
    line = b.order_delivery_line(s, o, b.order_delivery(s, o), item).id
    first, second = (
        _create_production_order(o.project_id, item.product_id, line, 6) for _ in range(2)
    )
    return Race(first, second, "batch_line_over_produced", _over_produced(line))


def new_and_changed_production_order(s: Session) -> Race:
    """8.13：订单要 10，新下一张排 6；同时把已有的一张从 1 改成 6。"""
    o = b.order(s)
    item = b.order_item(s, o)
    line = b.order_delivery_line(s, o, b.order_delivery(s, o), item).id
    existing = _create_production_order(o.project_id, item.product_id, line, 1)(s).id
    allocation = {"order_delivery_line_id": line, "quantity": 6}
    change = ProductionOrderUpdate(
        lines=[{"product_id": item.product_id, "quantity": 6, "allocations": [allocation]}]
    )
    return Race(
        _create_production_order(o.project_id, item.product_id, line, 6),
        lambda s: services.update_production_order(
            s, existing, change, today=TODAY, expected_version=1
        ),
        "batch_line_over_produced",
        _over_produced(line),
    )


RACES = [
    two_receipts_to_one_node,
    new_receipt_and_changed_receipt,
    new_shipment_and_new_event,
    changed_shipment_and_changed_event,
    two_production_orders_for_one_batch_line,
    new_and_changed_production_order,
]


@pytest.fixture(params=RACES, ids=lambda f: f.__name__)
def race(request, setup) -> Race:
    race = request.param(setup)
    setup.commit()
    return race


def test_without_gate_both_pass_and_rule_is_broken(engine, setup, race, monkeypatch):
    """去掉闸门锁：两个请求都看不到对方未提交的写入，检查都通过。"""
    monkeypatch.setattr(services, "_lock_gates", lambda *args: None)
    with _open(engine) as s1, _open(engine) as s2:
        race.first(s1)
        race.second(s2)
        s1.commit()
        s2.commit()
    assert race.broken(setup)


@pytest.mark.parametrize("order", ["first_then_second", "second_then_first"])
def test_with_gate_second_waits_and_is_rejected(engine, race, order):
    """有闸门锁：不论哪个先到，后到的等前一个提交，再用最新的数据检查，被拒绝。"""
    pair = (race.first, race.second)
    with pytest.raises(RuleViolation) as exc:
        _overlap(engine, *(pair if order == "first_then_second" else reversed(pair)))
    assert exc.value.code == race.code


def test_gate_does_not_block_payment_requests(engine, setup):
    """登记到账锁着节点时，给同一个节点登记请款不用等（锁的强度是 FOR NO KEY UPDATE）。"""
    o = b.order(setup)
    node = b.order_payment_node(setup, o, amount=100).id
    setup.commit()
    data = PaymentRequestCreate(order_payment_node_id=node, requested_on=date(2026, 5, 1))
    with _open(engine) as s1, _open(engine) as s2:
        _create_receipt(o, node, 60)(s1)
        s2.execute(text("SET LOCAL lock_timeout = '1ms'"))  # 要等就会报错
        services.create_payment_request(s2, data, today=TODAY)
        s2.commit()


# ---------- 同一条记录 ----------


def _rename(id: int, name: str, expected_version: int | None) -> Request:
    return lambda s: services.update_customer(
        s, id, CustomerUpdate(name=name), expected_version=expected_version
    )


@pytest.fixture
def customer(setup) -> int:
    id = b.customer(setup).id
    setup.commit()
    return id


def test_same_version_only_one_succeeds(engine, customer):
    with pytest.raises(VersionConflict) as exc:
        _overlap(engine, _rename(customer, "甲", 1), _rename(customer, "乙", 1))
    current = exc.value.current
    assert (current.name, current.version) == ("甲", 2)


def test_overwrite_waits_and_continues_from_latest_version(engine, customer):
    """不带版本号的修改也排队：在前一个的结果上加 1，不会两次都变成第 2 版。"""
    out = _overlap(engine, _rename(customer, "甲", 1), _rename(customer, "乙", None))
    assert (out.name, out.version) == ("乙", 3)


def test_delete_while_being_changed_is_rejected(engine, customer):
    with pytest.raises(VersionConflict):
        _overlap(
            engine,
            _rename(customer, "甲", 1),
            lambda s: services.delete_customer(s, customer, expected_version=1),
        )


# ---------- 等锁超时与死锁 ----------


def test_lock_timeout_is_set_on_every_connection(setup):
    assert setup.scalar(text("SHOW lock_timeout")) == f"{db.LOCK_TIMEOUT_SECONDS}s"


def test_lock_timeout_is_503_busy(engine, customer, concurrency_database_url, monkeypatch):
    monkeypatch.setattr(db, "LOCK_TIMEOUT_SECONDS", 0.05)
    app = create_app(Settings(database_url=concurrency_database_url, _env_file=None))

    @app.get("/_probe/lock")  # 没有经过服务层转换的等锁超时，由接口层兜底
    def lock() -> None:
        with app.state.session_factory() as s:
            s.execute(text("SELECT 1 FROM customer WHERE id = :id FOR UPDATE"), {"id": customer})

    with _open(engine) as s, TestClient(app) as client:
        _rename(customer, "甲", None)(s)
        for r in (
            client.patch(f"/customers/{customer}", json={"name": "乙"}),
            client.delete(f"/customers/{customer}"),
            client.get("/_probe/lock"),
        ):
            assert (r.status_code, r.json()["code"]) == (503, "busy")
            assert r.headers["retry-after"] == "1"
            assert r.headers["content-type"] == "application/problem+json"


def test_deadlock_is_busy_for_one_side(engine, setup):
    """不按约定的顺序加锁：数据库取消其中一个，另一个继续。"""
    o = b.order(setup)
    n1, n2 = (b.order_payment_node(setup, o).id for _ in range(2))
    setup.commit()

    def lock(s: Session, *ids: int) -> None:
        for id in ids:
            services._lock_gates(s, m.OrderPaymentNode, [id])

    def attempt(s: Session, id: int) -> str:
        try:
            lock(s, id)
        except Busy:
            return "busy"
        finally:
            s.rollback()
        return "ok"

    with _open(engine) as s1, _open(engine) as s2, ThreadPoolExecutor(1) as pool:
        lock(s1, n1)
        lock(s2, n2)
        blocked = _pid(s2)
        future = pool.submit(attempt, s2, n1)
        _wait_until_blocked(engine, blocked, by=_pid(s1))
        assert sorted([attempt(s1, n2), future.result(timeout=10)]) == ["busy", "ok"]
