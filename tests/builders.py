"""测试用的建行函数：每个函数写入一行合法数据并 flush，返回对象；关键字参数覆盖默认值。

约束测试在合法数据的基础上只改一处，断言被哪条约束拒绝。
"""

from itertools import count

from sqlalchemy.orm import Session

from sales_ops.business import models as m

_seq = count(1)


def _add(s: Session, obj):
    s.add(obj)
    s.flush()
    return obj


def project(s: Session, **kw) -> m.Project:
    n = next(_seq)
    return _add(s, m.Project(**{"code": f"T-{n}", "name": f"测试项目 {n}", **kw}))


def customer(s: Session, **kw) -> m.Customer:
    return _add(s, m.Customer(**{"name": "Test Customer", "country": "PER", **kw}))


def product(s: Session, **kw) -> m.Product:
    n = next(_seq)
    return _add(
        s, m.Product(**{"model": f"M-{n}", "name": "测试产品", "product_type": "goods", **kw})
    )
