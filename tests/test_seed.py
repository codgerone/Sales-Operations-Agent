from sqlalchemy import func, select, text

from sales_ops import cli
from sales_ops.business import models as m
from sales_ops.business.demo import DEMO_PROJECT_CODE, seed_demo
from sales_ops.config import Settings

# 第 2 步的事实表在种子数据补上之前不写入。
FACT_TABLES_NOT_SEEDED_YET = {
    "production_order",
    "production_line",
    "production_allocation",
    "shipment",
    "shipment_batch",
    "delivery_event",
    "payment_request",
    "payment_receipt",
    "receipt_allocation",
}


def _scalars(s, sql: str, **params):
    return s.execute(text(sql), params).scalars().all()


def test_seed_writes_demo_project(session):
    written = seed_demo(session)

    assert written is not None
    project_id = session.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE))
    assert project_id is not None
    # 第 1 步的 19 张表里，除代码表与 order_change（演示订单没有改单）外都有演示数据
    not_seeded = {"country", "currency", "order_change"} | FACT_TABLES_NOT_SEEDED_YET
    assert set(written) == set(m.Base.metadata.tables) - not_seeded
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
