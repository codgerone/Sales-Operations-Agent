"""事实表（第 2 步）的约束：每条一个用例，在合法数据上只改一处，断言错误中出现那条约束的名字。

约束清单见提案 docs/changes/v1.2.md 第 2 步"数据库约束"。
"""

from datetime import date

import builders as b
import pytest
from sqlalchemy.exc import IntegrityError


def case(constraint: str, violate, note: str = ""):
    return pytest.param(constraint, violate, id=f"{constraint}-{note}" if note else constraint)


# ---------- 生产 ----------


def _dup_production_no(s):
    b.production_order(s, production_no="PRD-DUP")
    b.production_order(s, production_no="PRD-DUP")


def _production_order(**kw):
    return lambda s: b.production_order(s, **kw)


def _production_line(**kw):
    return lambda s: b.production_line(s, b.production_order(s), **kw)


def _production_allocation(**kw):
    def violate(s):
        line = b.production_line(s, b.production_order(s))
        b.production_allocation(s, line, b.batch_line(s), **kw)

    return violate


def _dup_production_allocation(s):
    line = b.production_line(s, b.production_order(s))
    odl = b.batch_line(s)
    b.production_allocation(s, line, odl, quantity=4)
    b.production_allocation(s, line, odl, quantity=6)


CASES = [
    # ---------- 生产 ----------
    case("uq_production_order_production_no", _dup_production_no),
    case("ck_production_order_production_no_not_blank", _production_order(production_no=" ")),
    case(
        "ck_production_order_completed_after_issued",
        _production_order(issued_on=date(2026, 3, 1), completed_on=date(2026, 2, 1)),
    ),
    case("ck_production_line_quantity_positive", _production_line(quantity=0)),
    case("ck_production_allocation_quantity_positive", _production_allocation(quantity=-1)),
    case("uq_production_allocation_line_pair", _dup_production_allocation),
]


@pytest.mark.parametrize(("constraint", "violate"), CASES)
def test_constraint_rejects(session, constraint, violate):
    with pytest.raises(IntegrityError) as exc:
        violate(session)
    assert constraint in str(exc.value)


def test_one_production_line_allocated_to_several_batch_lines(session):
    """一行生产明细可以分给多张订单的批次明细（按产品聚合，规则 8.4）。"""
    line = b.production_line(session, b.production_order(session), quantity=10)
    b.production_allocation(session, line, b.batch_line(session), quantity=4)
    b.production_allocation(session, line, b.batch_line(session), quantity=6)
