from datetime import date

from sqlalchemy import func, select, text

from sales_ops import cli
from sales_ops.config import Settings
from sales_ops.ledger import models as m
from sales_ops.ledger.demo import DEMO_PROJECT_CODE, seed_demo


def _scalars(s, sql: str, **params):
    return s.execute(text(sql), params).scalars().all()


def test_seed_writes_demo_project(session):
    written = seed_demo(session)

    assert written is not None
    project_id = session.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE))
    assert project_id is not None
    # 除代码表、order_change（演示订单没有改单）与审计外，台账的每张表都有演示数据
    not_seeded = {"country", "currency", "order_change", "audit_operation", "audit_change"}
    ledger = {
        mapper.local_table.name
        for mapper in m.Base.registry.mappers
        if mapper.class_.__module__ == m.__name__
    }
    assert set(written) == ledger - not_seeded
    contracts = session.scalars(select(m.Contract).filter_by(project_id=project_id)).all()
    orders = session.scalars(select(m.CustomerOrder).filter_by(project_id=project_id)).all()
    assert len(contracts) == 2 and len(orders) == 2
    assert {o.kind for o in orders} == {"customer", "contract"}

    # 来源三种取值都出现；按批的条款展开为每批一个节点；三种适用范围都出现
    sources = _scalars(
        session,
        "SELECT source FROM order_item UNION SELECT source FROM order_delivery"
        " UNION SELECT source FROM order_payment_node",
    )
    assert set(sources) == {"order", "contract", "contract_and_order"}
    assert set(_scalars(session, "SELECT applies_to FROM contract_payment_term")) == {
        "each_order",
        "each_batch",
        "one_batch",
    }
    expanded = _scalars(
        session,
        "SELECT count(*) FROM order_payment_node n JOIN contract_payment_term t"
        " ON t.id = n.contract_payment_term_id WHERE t.applies_to = 'each_batch'",
    )
    assert expanded == [2]

    # 补充合同：第 2 版改了 3 行、新增 2 行
    changes = _scalars(
        session,
        "SELECT ch.change_type FROM contract_change ch"
        " JOIN contract_version v ON v.id = ch.contract_version_id WHERE v.version_no = 2",
    )
    assert sorted(changes) == ["added", "added", "modified", "modified", "modified"]


def test_seed_amounts_and_quantities_add_up(session):
    """种子数据自身一致：明细金额 = 数量 × 单价，各行之和 = 总额，批次数量之和 = 明细数量，节点之和 = 总额。"""
    seed_demo(session)
    for doc, item, line in [
        ("contract", "contract_item", "contract_delivery_line"),
        ("customer_order", "order_item", "order_delivery_line"),
    ]:
        fk = "contract_id" if doc == "contract" else "order_id"
        item_fk = f"{item}_id"
        assert (
            _scalars(session, f"SELECT id FROM {item} WHERE amount <> quantity * unit_price") == []
        )
        assert (
            _scalars(
                session,
                f"SELECT d.id FROM {doc} d JOIN {item} i ON i.{fk} = d.id"
                " GROUP BY d.id, d.total_amount HAVING sum(i.amount) <> d.total_amount",
            )
            == []
        )
        assert (
            _scalars(
                session,
                f"SELECT i.id FROM {item} i JOIN {line} l ON l.{item_fk} = i.id"
                " GROUP BY i.id, i.quantity HAVING sum(l.quantity) <> i.quantity",
            )
            == []
        )
    assert (
        _scalars(
            session,
            "SELECT o.id FROM customer_order o JOIN order_payment_node n ON n.order_id = o.id"
            " GROUP BY o.id, o.total_amount HAVING sum(n.amount) <> o.total_amount",
        )
        == []
    )


# 验收步骤 5 的两个查询（提案"附：第 2 步验收 SQL"），状态由事实算出、不存储。
NODE_STATUS_SQL = """
SELECT coalesce(o.order_no, '(合同订单)') AS order_no, n.seq, n.amount AS receivable,
       coalesce(sum(a.amount), 0) AS received,
       n.amount - coalesce(sum(a.amount), 0) AS outstanding,
       n.due_date,
       n.amount > coalesce(sum(a.amount), 0) AND n.due_date < :as_of AS overdue
FROM order_payment_node n
JOIN customer_order o ON o.id = n.order_id
JOIN project p ON p.id = o.project_id
LEFT JOIN receipt_allocation a ON a.order_payment_node_id = n.id
WHERE p.code = 'DEMO-01'
GROUP BY o.id, n.id
ORDER BY o.id, n.seq
"""

ON_TIME_SQL = """
SELECT coalesce(o.order_no, '(合同订单)') AS order_no, d.batch_no, o.incoterm, d.due_date,
       CASE WHEN o.incoterm IN ('DAP', 'DPU', 'DDP') THEN sb.delivered_on
            ELSE s.shipped_on END AS delivered_at_point,
       CASE WHEN o.incoterm IN ('DAP', 'DPU', 'DDP') THEN sb.delivered_on
            ELSE s.shipped_on END <= d.due_date AS on_time
FROM order_delivery d
JOIN customer_order o ON o.id = d.order_id
JOIN project p ON p.id = o.project_id
LEFT JOIN shipment_batch sb ON sb.order_delivery_id = d.id
LEFT JOIN shipment s ON s.id = sb.shipment_id
WHERE p.code = 'DEMO-01'
ORDER BY o.id, d.batch_no
"""


def test_seed_payment_status(session):
    """节点状态：预付款分两笔收齐；两个到货款由一笔到账收齐；余款请款两次仍未收、逾期。"""
    seed_demo(session)
    rows = session.execute(text(NODE_STATUS_SQL), {"as_of": date(2026, 10, 1)}).all()
    status = [(r.order_no, r.seq, r.outstanding, r.overdue) for r in rows]
    assert status == [
        ("PO-AND-0001", 1, 0, False),
        ("PO-AND-0001", 2, 0, False),
        ("PO-AND-0001", 3, 0, False),
        ("PO-AND-0001", 4, 9600, True),
        ("(合同订单)", 1, 0, False),
        ("(合同订单)", 2, 0, False),  # 发货前款没有到期日，已收齐
    ]
    pairs = _scalars(
        session,
        "SELECT count(*) FROM receipt_allocation GROUP BY receipt_id HAVING count(*) > 1",
    )
    assert pairs == [2]  # 一笔到账分给两个节点
    requested_twice = _scalars(
        session,
        "SELECT count(*) FROM payment_request GROUP BY order_payment_node_id HAVING count(*) > 1",
    )
    assert requested_twice == [2]


def test_seed_on_time_delivery_by_incoterm(session):
    """DAP 看各批送达日（同一次出运、送达日不同），FOB 看装船日。"""
    seed_demo(session)
    rows = session.execute(text(ON_TIME_SQL)).all()
    assert [(r.order_no, r.batch_no, r.incoterm, r.on_time) for r in rows] == [
        ("PO-AND-0001", 1, "DAP", False),
        ("PO-AND-0001", 2, "DAP", True),
        ("(合同订单)", 1, "FOB", True),
    ]
    shipments = _scalars(
        session,
        "SELECT count(DISTINCT sb.delivered_on) FROM shipment_batch sb"
        " GROUP BY sb.shipment_id HAVING count(*) > 1",
    )
    assert shipments == [2]  # 合并出运的两批各自送达


def test_seed_facts_add_up(session):
    """生产分配之和 = 生产明细数量、产品一致；一行生产明细聚合两个客户；到账分配之和 = 到账金额。"""
    seed_demo(session)
    assert (
        _scalars(
            session,
            "SELECT l.id FROM production_line l JOIN production_allocation a"
            " ON a.production_line_id = l.id GROUP BY l.id HAVING sum(a.quantity) <> l.quantity",
        )
        == []
    )
    assert (
        _scalars(
            session,
            "SELECT a.id FROM production_allocation a"
            " JOIN production_line l ON l.id = a.production_line_id"
            " JOIN order_delivery_line dl ON dl.id = a.order_delivery_line_id"
            " JOIN order_item i ON i.id = dl.order_item_id WHERE i.product_id <> l.product_id",
        )
        == []
    )
    customers_per_line = _scalars(
        session,
        "SELECT count(DISTINCT o.customer_id) FROM production_allocation a"
        " JOIN order_delivery_line dl ON dl.id = a.order_delivery_line_id"
        " JOIN customer_order o ON o.id = dl.order_id GROUP BY a.production_line_id",
    )
    assert customers_per_line and set(customers_per_line) == {2}
    assert (
        _scalars(
            session,
            "SELECT r.id FROM payment_receipt r JOIN receipt_allocation a ON a.receipt_id = r.id"
            " GROUP BY r.id HAVING sum(a.amount) <> r.amount",
        )
        == []
    )


def test_seed_twice_writes_once(session):
    assert seed_demo(session) is not None
    count = session.scalar(select(func.count()).select_from(m.Contract))

    assert seed_demo(session) is None
    assert session.scalar(select(func.count()).select_from(m.Contract)) == count


def test_seed_demo_command_without_tables(empty_migrations_database, monkeypatch, capsys):
    """未迁移的库：提示先执行迁移，退出码与 check 的"迁移不是最新"相同。"""
    monkeypatch.setenv("DATABASE_URL", empty_migrations_database)
    monkeypatch.setattr(cli, "Settings", lambda: Settings(_env_file=None))
    assert cli.main(["seed-demo"]) == cli.EXIT_MIGRATION
    assert "alembic upgrade head" in capsys.readouterr().out
