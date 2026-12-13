"""业务台账的写入：主数据与事实的新建、修改、删除，以及写入时的规则检查。

约定（docs/changes/v1.3.md "事务"）：
- 服务函数只 flush，不提交：事务边界由调用方决定（HTTP 接口一个请求一个事务；以后的导入流程
  可以把多次写入放进一个事务）。
- 输入是 schemas 中的写入模型，输出是输出模型；错误是 ledger.errors 中的异常，不是 HTTP 异常。
- 引用的记录不存在时先查出并抛 ReferenceNotFound，指出是输入中的哪个字段；数据库约束是最后一道防线，
  flush 时的约束错误转换成 Duplicate / StillReferenced / ConstraintViolation。
"""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m
from sales_ops.ledger.errors import ReferenceNotFound, from_integrity_error
from sales_ops.ledger.queries import get_existing
from sales_ops.ledger.schemas import (
    CustomerCreate,
    CustomerOut,
    CustomerUpdate,
    ProductCreate,
    ProductOut,
    ProductUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
)

# ---------- 通用 ----------


def _flush(s: Session, *, deleting: bool = False) -> None:
    try:
        s.flush()
    except IntegrityError as exc:
        raise from_integrity_error(exc, deleting=deleting) from exc


def _require(s: Session, model: type, key: Any, field: Sequence[str | int]) -> Any:
    """输入中引用的记录必须存在。"""
    obj = s.get(model, key)
    if obj is None:
        raise ReferenceNotFound(field, model.__tablename__, key)
    return obj


def _changes(data: BaseModel) -> dict[str, Any]:
    """修改请求中客户端实际传了的字段（JSON Merge Patch：传 null 是清空，不传是不变）。"""
    return data.model_dump(exclude_unset=True)


def _apply(obj: Any, changes: dict[str, Any]) -> None:
    for field, value in changes.items():
        setattr(obj, field, value)


def _delete(s: Session, model: type, id: int) -> None:
    """删除一行：子记录随之删除（CASCADE）；仍被别处引用时抛 StillReferenced。"""
    s.delete(get_existing(s, model, id))
    _flush(s, deleting=True)


# ---------- 项目 ----------


def create_project(s: Session, data: ProjectCreate) -> ProjectOut:
    project = m.Project(**data.model_dump())
    s.add(project)
    _flush(s)
    return ProjectOut.model_validate(project)


def update_project(s: Session, id: int, data: ProjectUpdate) -> ProjectOut:
    project = get_existing(s, m.Project, id)
    _apply(project, _changes(data))
    _flush(s)
    return ProjectOut.model_validate(project)


def delete_project(s: Session, id: int) -> None:
    _delete(s, m.Project, id)


# ---------- 客户 ----------


def create_customer(s: Session, data: CustomerCreate) -> CustomerOut:
    _require(s, m.Country, data.country, ("country",))
    customer = m.Customer(**data.model_dump())
    s.add(customer)
    _flush(s)
    return CustomerOut.model_validate(customer)


def update_customer(s: Session, id: int, data: CustomerUpdate) -> CustomerOut:
    customer = get_existing(s, m.Customer, id)
    changes = _changes(data)
    if "country" in changes:
        _require(s, m.Country, changes["country"], ("country",))
    _apply(customer, changes)
    _flush(s)
    return CustomerOut.model_validate(customer)


def delete_customer(s: Session, id: int) -> None:
    _delete(s, m.Customer, id)


# ---------- 产品 ----------


def create_product(s: Session, data: ProductCreate) -> ProductOut:
    product = m.Product(**data.model_dump())
    s.add(product)
    _flush(s)
    return ProductOut.model_validate(product)


def update_product(s: Session, id: int, data: ProductUpdate) -> ProductOut:
    product = get_existing(s, m.Product, id)
    _apply(product, _changes(data))
    _flush(s)
    return ProductOut.model_validate(product)


def delete_product(s: Session, id: int) -> None:
    _delete(s, m.Product, id)
