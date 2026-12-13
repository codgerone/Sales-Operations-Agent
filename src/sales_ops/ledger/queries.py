"""业务台账的只读查询：列表、详情。返回 schemas 中的输出模型，不修改数据。"""

from typing import Any, TypeVar

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m
from sales_ops.ledger.errors import NotFound
from sales_ops.ledger.schemas import (
    CountryOut,
    CurrencyOut,
    CustomerOut,
    OutModel,
    Page,
    ProductOut,
    ProjectOut,
)

O = TypeVar("O", bound=OutModel)


def _page(s: Session, stmt: Select, out: type[O], *, limit: int, offset: int) -> Page[O]:
    """stmt 已带过滤与排序；total 是过滤后的总行数。"""
    total = s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = s.scalars(stmt.limit(limit).offset(offset))
    return Page[out](items=[out.model_validate(r) for r in rows], total=total)


def _contains(q: str, *columns: Any) -> Any:
    """任一列包含 q（不区分大小写；q 中的 % 与 _ 按字面匹配）。"""
    return or_(*(c.icontains(q, autoescape=True) for c in columns))


def get_existing(s: Session, model: type, id: Any) -> Any:
    """按主键取一行；不存在时抛 NotFound。"""
    obj = s.get(model, id)
    if obj is None:
        raise NotFound(model.__tablename__, id)
    return obj


# ---------- 代码表 ----------


def list_countries(s: Session, *, q: str | None, limit: int, offset: int) -> Page[CountryOut]:
    stmt = select(m.Country).order_by(m.Country.code)
    if q:
        stmt = stmt.where(_contains(q, m.Country.code, m.Country.name_zh, m.Country.name_en))
    return _page(s, stmt, CountryOut, limit=limit, offset=offset)


def list_currencies(s: Session, *, q: str | None, limit: int, offset: int) -> Page[CurrencyOut]:
    stmt = select(m.Currency).order_by(m.Currency.code)
    if q:
        stmt = stmt.where(_contains(q, m.Currency.code, m.Currency.name_zh))
    return _page(s, stmt, CurrencyOut, limit=limit, offset=offset)


# ---------- 主数据 ----------


def list_projects(s: Session, *, q: str | None, limit: int, offset: int) -> Page[ProjectOut]:
    stmt = select(m.Project).order_by(m.Project.id)
    if q:
        stmt = stmt.where(_contains(q, m.Project.code, m.Project.name))
    return _page(s, stmt, ProjectOut, limit=limit, offset=offset)


def list_customers(
    s: Session, *, q: str | None, country: str | None, limit: int, offset: int
) -> Page[CustomerOut]:
    stmt = select(m.Customer).order_by(m.Customer.id)
    if q:
        stmt = stmt.where(_contains(q, m.Customer.name))
    if country:
        stmt = stmt.where(m.Customer.country == country)
    return _page(s, stmt, CustomerOut, limit=limit, offset=offset)


def get_customer(s: Session, id: int) -> CustomerOut:
    return CustomerOut.model_validate(get_existing(s, m.Customer, id))


def list_products(
    s: Session, *, q: str | None, product_type: str | None, limit: int, offset: int
) -> Page[ProductOut]:
    stmt = select(m.Product).order_by(m.Product.id)
    if q:
        stmt = stmt.where(_contains(q, m.Product.model, m.Product.name))
    if product_type:
        stmt = stmt.where(m.Product.product_type == product_type)
    return _page(s, stmt, ProductOut, limit=limit, offset=offset)


def get_product(s: Session, id: int) -> ProductOut:
    return ProductOut.model_validate(get_existing(s, m.Product, id))
