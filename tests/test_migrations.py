import re

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import CheckConstraint, inspect, text

from sales_ops.db import Base, alembic_config, create_engine_from
from sales_ops.ledger import models as ledger_models  # noqa: F401  注册模型到 Base.metadata
from sales_ops.llm import models as llm_models  # noqa: F401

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


def _metadata_checks() -> dict[str, CheckConstraint]:
    return {
        ck.name: ck
        for table in Base.metadata.tables.values()
        for ck in table.constraints
        if isinstance(ck, CheckConstraint)
    }


def _database_checks(conn) -> dict[str, str]:
    """数据库中 public 模式下全部 CHECK 约束：约束名 → 定义文本（不含 NOT NULL）。"""
    rows = conn.execute(
        text(
            "SELECT conname, pg_get_constraintdef(c.oid) FROM pg_constraint c"
            " JOIN pg_namespace n ON n.oid = c.connamespace"
            " WHERE c.contype = 'c' AND n.nspname = 'public'"
        )
    )
    return dict(rows.all())


def test_check_constraints_match_latest_migration(engine):
    """compare_metadata 不比较 CHECK 约束：这里按约束名比对模型与数据库。"""
    with engine.connect() as conn:
        assert set(_database_checks(conn)) == set(_metadata_checks())


def test_enum_checks_match_vocab(engine):
    """数据库中每个枚举 CHECK 的取值清单与代码中的枚举一致：改了枚举就必须有迁移。"""
    with engine.connect() as conn:
        definitions = _database_checks(conn)
    enum_checks = {n: ck for n, ck in _metadata_checks().items() if "enum" in ck.info}
    assert enum_checks
    for name, ck in enum_checks.items():
        in_database = set(re.findall(r"'([^']*)'::text", definitions[name]))
        assert in_database == {member.value for member in ck.info["enum"]}, name


def test_foreign_key_columns_are_indexed(engine):
    """每个外键列都是某个索引（含主键、唯一约束）的首列：按外键查询、删除父行时不必全表扫描。"""
    inspector = inspect(engine)
    missing = []
    for table in inspector.get_table_names():
        leading = {ix["column_names"][0] for ix in inspector.get_indexes(table)}
        leading |= {uq["column_names"][0] for uq in inspector.get_unique_constraints(table)}
        leading |= set(inspector.get_pk_constraint(table)["constrained_columns"][:1])
        for fk in inspector.get_foreign_keys(table):
            missing += [f"{table}.{col}" for col in fk["constrained_columns"] if col not in leading]
    assert missing == []


def test_constraint_and_index_names_fit_postgres_limit():
    """PostgreSQL 标识符最长 63 字节；按命名约定生成的名字超长时会被截断并加哈希，须改为显式命名。"""
    names = [
        str(item.name)
        for table in Base.metadata.tables.values()
        for item in [*table.constraints, *table.indexes]
    ]
    assert [n for n in names if len(n.encode()) > 63] == []
