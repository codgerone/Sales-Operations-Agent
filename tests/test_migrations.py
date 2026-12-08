import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text

from sales_ops.business import models  # noqa: F401  注册模型到 Base.metadata
from sales_ops.db import Base, alembic_config, create_engine_from

CREATE_CUSTOMER = "be4f2bce3a48"
ADD_CUSTOMER_COUNTRY = "5a9323a40318"


def _tables(url: str) -> set[str]:
    engine = create_engine_from(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_downgrade_upgrade(empty_migrations_database):
    """在空库上 upgrade head → downgrade base → upgrade head，每个迁移的升降都能执行。"""
    url = empty_migrations_database
    cfg = alembic_config(url)

    command.upgrade(cfg, "head")
    assert "customer" in _tables(url)

    command.downgrade(cfg, "base")
    assert _tables(url) == {"alembic_version"}

    command.upgrade(cfg, "head")
    assert "customer" in _tables(url)


def test_models_match_latest_migration(engine):
    """迁移到最新的库与模型比较无差异：改了模型就必须有对应迁移。"""
    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == []


def test_customer_country_migration_stops_on_existing_rows(empty_migrations_database):
    """已有客户行时，加 country 的迁移停下并列出这些行，整体回滚（V1.2 提案第 1 步"迁移"）。"""
    url = empty_migrations_database
    cfg = alembic_config(url)
    command.upgrade(cfg, CREATE_CUSTOMER)
    engine = create_engine_from(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO customer (name) VALUES ('V1.1 验收客户')"))

        with pytest.raises(RuntimeError, match="V1.1 验收客户"):
            command.upgrade(cfg, ADD_CUSTOMER_COUNTRY)

        with engine.connect() as conn:
            assert MigrationContext.configure(conn).get_current_heads() == (CREATE_CUSTOMER,)
        assert "country" not in _tables(url)
    finally:
        engine.dispose()
