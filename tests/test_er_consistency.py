"""ER 图与数据库模型一致：业务模型（docs/business-model.mmd）与系统表（docs/system-model.mmd）。

- 两份图合起来等于数据库的全部表，没有重复。
- 每个属性是一列，类型一致；PK、FK、UK 标记与模型的主键、外键、唯一约束一致。
- 模型多出的列只能是 IMPLEMENTATION_COLUMNS 中逐个列明的列。
"""

import re

import pytest
from sqlalchemy import (
    CHAR,
    BigInteger,
    Date,
    DateTime,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from sales_ops.config import PROJECT_ROOT
from sales_ops.db import Base
from sales_ops.ledger import models as ledger_models  # noqa: F401  注册模型到 Base.metadata
from sales_ops.llm import models as llm_models  # noqa: F401

DOCS = PROJECT_ROOT / "docs"

# 业务模型图不画、只为实现服务的列：每张表的 created_at，复合外键用的冗余列，聚合根的版本号。
VERSIONED = {
    "project",
    "customer",
    "product",
    "payment_receipt",
    "payment_request",
    "delivery_event",
    "shipment",
    "production_order",
}
IMPLEMENTATION_COLUMNS = {
    **{table: {"version"} for table in VERSIONED},
    "contract_delivery_line": {"contract_id"},
    "order_delivery_line": {"order_id"},
}
CREATED_AT = {"created_at"}  # 系统表图画出这一列，业务模型图不画

ER_TYPES = {
    "bigint": BigInteger,
    "int": Integer,
    "text": Text,
    "char": CHAR,
    "decimal": Numeric,
    "date": Date,
    "timestamptz": DateTime,
    "jsonb": JSONB,
}

ENTITY = re.compile(r"^\s*([A-Z_]+) \{\n(.*?)\n\s*\}", re.MULTILINE | re.DOTALL)
ATTRIBUTE = re.compile(r'^\s*(\w+)\s+(\w+)((?:\s*,?\s*(?:PK|FK|UK))*)\s*(?:"[^"]*")?\s*$')


def parse_er(text: str) -> dict[str, dict[str, tuple[str, set[str]]]]:
    """实体（小写表名）→ 属性名 →（ER 类型, 键标记集合）。"""
    entities = {}
    for name, body in ENTITY.findall(text):
        attributes = {}
        for line in body.splitlines():
            if not line.strip():
                continue
            match = ATTRIBUTE.match(line)
            assert match, f"无法解析 {name} 的属性行：{line!r}"
            er_type, attr, keys = match.groups()
            attributes[attr] = (er_type, set(re.findall(r"PK|FK|UK", keys)))
        entities[name.lower()] = attributes
    return entities


BUSINESS = parse_er((DOCS / "business-model.mmd").read_text(encoding="utf-8"))
SYSTEM = parse_er((DOCS / "system-model.mmd").read_text(encoding="utf-8"))
ER = BUSINESS | SYSTEM
TABLES = Base.metadata.tables
ENTITIES = sorted(ER)


def test_er_files_are_parsed():
    assert len(BUSINESS) == 28
    assert BUSINESS.keys() & SYSTEM.keys() == set()
    assert ER["contract"]["incoterm"] == ("text", set())
    assert ER["project"]["code"] == ("text", {"UK"})
    assert ER["audit_change"]["created_at"] == ("timestamptz", set())


def test_tables_match_entities():
    assert set(TABLES) == set(ER)


@pytest.mark.parametrize("table", ENTITIES)
def test_columns_match_attributes(table):
    columns = set(TABLES[table].columns.keys())
    attributes = set(ER[table])
    assert attributes - columns == set(), "ER 图中有、模型中没有的列"
    extra = IMPLEMENTATION_COLUMNS.get(table, set()) | (CREATED_AT if table in BUSINESS else set())
    assert columns - attributes == extra, "模型多出的列须逐个列明"


@pytest.mark.parametrize("table", ENTITIES)
def test_types_and_keys_match(table):
    t = TABLES[table]
    foreign_key_columns = {c.name for fk in t.foreign_key_constraints for c in fk.columns}
    unique_columns = {
        uq.columns.keys()[0]
        for uq in t.constraints
        if isinstance(uq, UniqueConstraint) and len(uq.columns) == 1
    }
    for attr, (er_type, keys) in ER[table].items():
        column = t.columns[attr]
        assert isinstance(column.type, ER_TYPES[er_type]), f"{table}.{attr} 类型"
        assert column.primary_key == ("PK" in keys), f"{table}.{attr} 主键"
        assert (attr in foreign_key_columns) == ("FK" in keys), f"{table}.{attr} 外键"
        assert (attr in unique_columns) == ("UK" in keys), f"{table}.{attr} 唯一"
