"""每条数据库约束一个用例：在合法数据上只改一处，断言错误中出现那条约束的名字。

约束清单见提案 docs/changes/v1.2.md 第 1 步"数据库约束"。
"""

import builders as b
import pytest
from sqlalchemy.exc import IntegrityError


def _dup_project_code(s):
    b.project(s, code="DUP")
    b.project(s, code="DUP")


def _dup_product_model(s):
    b.product(s, model="DUP")
    b.product(s, model="DUP")


CASES = [
    # ---------- 主数据 ----------
    ("uq_project_code", _dup_project_code),
    ("ck_project_code_not_blank", lambda s: b.project(s, code="  ")),
    ("ck_project_awaiting_enum", lambda s: b.project(s, awaiting="invoice")),
    ("uq_product_model", _dup_product_model),
    ("ck_product_model_not_blank", lambda s: b.product(s, model="")),
    ("ck_product_product_type_enum", lambda s: b.product(s, product_type="hardware")),
    ("fk_customer_country_country", lambda s: b.customer(s, country="XYZ")),
]


@pytest.mark.parametrize(("constraint", "violate"), CASES, ids=[c[0] for c in CASES])
def test_constraint_rejects(session, constraint, violate):
    with pytest.raises(IntegrityError) as exc:
        violate(session)
    assert constraint in str(exc.value)
