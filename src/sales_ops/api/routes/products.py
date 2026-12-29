"""产品：列表、详情、新建、修改、删除。"""

from typing import Annotated

from fastapi import APIRouter, Query

from sales_ops.api.deps import PageDep, SessionDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import Page, ProductCreate, ProductOut, ProductUpdate
from sales_ops.ledger.vocab import ProductType

router = APIRouter(prefix="/products", tags=["产品"])


@router.get("", summary="产品列表", responses=problem_responses("validation_error"))
def list_products(
    s: SessionDep,
    page: PageDep,
    q: Annotated[str | None, Query(description="型号或品名包含")] = None,
    product_type: Annotated[ProductType | None, Query(description="产品类型")] = None,
) -> Page[ProductOut]:
    return queries.list_products(
        s, q=q, product_type=product_type, limit=page.limit, offset=page.offset
    )


@router.get(
    "/{id}", summary="产品详情", responses=problem_responses("not_found", "validation_error")
)
def get_product(id: int, s: SessionDep) -> ProductOut:
    return queries.get_product(s, id)


@router.post(
    "",
    status_code=201,
    summary="新建产品",
    responses=problem_responses("validation_error", "duplicate", "constraint_violation", "busy"),
)
def create_product(data: ProductCreate, s: WriteSessionDep) -> ProductOut:
    out = services.create_product(s, data)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改产品",
    responses=problem_responses(
        "not_found",
        "version_conflict",
        "validation_error",
        "duplicate",
        "constraint_violation",
        "busy",
    ),
)
def update_product(
    id: int, data: ProductUpdate, s: WriteSessionDep, version: VersionDep = None
) -> ProductOut:
    out = services.update_product(s, id, data, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除产品（仍被明细引用时拒绝）",
    responses=problem_responses(
        "not_found", "version_conflict", "still_referenced", "validation_error", "busy"
    ),
)
def delete_product(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_product(s, id, expected_version=version)
    s.commit()
