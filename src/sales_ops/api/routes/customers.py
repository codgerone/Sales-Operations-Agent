"""客户：列表、详情、新建、修改、删除。"""

from typing import Annotated

from fastapi import APIRouter, Query

from sales_ops.api.deps import PageDep, SessionDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import CustomerCreate, CustomerOut, CustomerUpdate, Page

router = APIRouter(prefix="/customers", tags=["客户"])


@router.get("", summary="客户列表", responses=problem_responses("validation_error"))
def list_customers(
    s: SessionDep,
    page: PageDep,
    q: Annotated[str | None, Query(description="名称包含")] = None,
    country: Annotated[str | None, Query(description="国家代码")] = None,
) -> Page[CustomerOut]:
    return queries.list_customers(s, q=q, country=country, limit=page.limit, offset=page.offset)


@router.get(
    "/{id}", summary="客户详情", responses=problem_responses("not_found", "validation_error")
)
def get_customer(id: int, s: SessionDep) -> CustomerOut:
    return queries.get_customer(s, id)


@router.post(
    "",
    status_code=201,
    summary="新建客户",
    responses=problem_responses(
        "validation_error", "reference_not_found", "constraint_violation", "busy"
    ),
)
def create_customer(data: CustomerCreate, s: WriteSessionDep) -> CustomerOut:
    out = services.create_customer(s, data)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改客户",
    responses=problem_responses(
        "not_found",
        "version_conflict",
        "validation_error",
        "reference_not_found",
        "constraint_violation",
        "busy",
    ),
)
def update_customer(
    id: int, data: CustomerUpdate, s: WriteSessionDep, version: VersionDep = None
) -> CustomerOut:
    out = services.update_customer(s, id, data, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除客户（仍被合同、订单或到账引用时拒绝）",
    responses=problem_responses(
        "not_found", "version_conflict", "still_referenced", "validation_error", "busy"
    ),
)
def delete_customer(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_customer(s, id, expected_version=version)
    s.commit()
