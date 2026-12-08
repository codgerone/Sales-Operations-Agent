"""ER 图（docs/business-model.mmd）与数据库模型一致。

- ER 图中的每个实体是一张表（第 2 步的事实表建好之前，列在 NOT_YET_BUILT 中）；模型中没有 ER 图之外的表。
- 每个属性是一列，类型一致；PK、FK、UK 标记与模型的主键、外键、唯一约束一致。
- 模型多出的列只能是 IMPLEMENTATION_COLUMNS 中逐个列明的列。
"""

import re

import pytest
from sqlalchemy import CHAR, BigInteger, Date, Integer, Numeric, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from sales_ops.business import models  # noqa: F401  注册模型到 Base.metadata
from sales_ops.config import PROJECT_ROOT
from sales_ops.db import Base

ER_FILE = PROJECT_ROOT / "docs" / "business-model.mmd"

# V1.2 第 2 步（事实）才建的表。
NOT_YET_BUILT = {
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

# ER 图不画、只为实现服务的列（提案"通用约定"）：每张表的 created_at，加上复合外键用的冗余列。
IMPLEMENTATION_COLUMNS = {
    "contract_delivery_line": {"contract_id"},
    "order_delivery_line": {"order_id"},
}
ALL_TABLES_EXTRA = {"created_at"}

ER_TYPES = {
    "bigint": BigInteger,
    "int": Integer,
    "text": Text,
    "char": CHAR,
    "decimal": Numeric,
    "date": Date,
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


ER = parse_er(ER_FILE.read_text(encoding="utf-8"))
TABLES = Base.metadata.tables
BUILT = sorted(set(ER) - NOT_YET_BUILT)


def test_er_file_is_parsed():
    assert len(ER) == 28
    assert ER["contract"]["incoterm"] == ("text", set())
    assert ER["project"]["code"] == ("text", {"UK"})


def test_tables_match_entities():
    assert set(TABLES) == set(ER) - NOT_YET_BUILT
    assert NOT_YET_BUILT <= set(ER)


@pytest.mark.parametrize("table", BUILT)
def test_columns_match_attributes(table):
    columns = set(TABLES[table].columns.keys())
    attributes = set(ER[table])
    assert attributes - columns == set(), "ER 图中有、模型中没有的列"
    extra = IMPLEMENTATION_COLUMNS.get(table, set()) | ALL_TABLES_EXTRA
    assert columns - attributes == extra, "模型多出的列须逐个列明"


@pytest.mark.parametrize("table", BUILT)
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
