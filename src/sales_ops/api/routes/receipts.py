"""到账：列表、详情、登记、修改、删除。分配随到账一起提交；到账可以分给不同项目的节点（规则 2.6）。"""

from typing import Annotated

from fastapi import APIRouter, Query

from sales_ops.api.deps import PageDep, SessionDep, TodayDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import Page, ReceiptCreate, ReceiptDetail, ReceiptUpdate

router = APIRouter(prefix="/receipts", tags=["到账"])

WRITE_ERRORS = (
    "validation_error",
    "children_required",
    "actual_date_in_future",
    "reference_not_found",
    "receipt_customer_mismatch",
    "receipt_currency_mismatch",
    "receipt_not_fully_allocated",
    "node_over_received",
    "duplicate",
    "constraint_violation",
    "busy",
)


@router.get("", summary="到账列表（带分配）", responses=problem_responses("validation_error"))
def list_receipts(
    s: SessionDep,
    page: PageDep,
    customer_id: Annotated[int | None, Query(description="客户 id")] = None,
) -> Page[ReceiptDetail]:
    return queries.list_receipts(s, customer_id=customer_id, limit=page.limit, offset=page.offset)


@router.get(
    "/{id}",
    summary="到账详情（带分配）",
    responses=problem_responses("not_found", "validation_error"),
)
def get_receipt(id: int, s: SessionDep) -> ReceiptDetail:
    return queries.get_receipt(s, id)


@router.post(
    "", status_code=201, summary="登记到账及其分配", responses=problem_responses(*WRITE_ERRORS)
)
def create_receipt(data: ReceiptCreate, s: WriteSessionDep, today: TodayDep) -> ReceiptDetail:
    out = services.create_receipt(s, data, today=today)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改到账；传 allocations 时整体替换分配",
    responses=problem_responses(
        "not_found", "version_conflict", "ownership_immutable", *WRITE_ERRORS
    ),
)
def update_receipt(
    id: int, data: ReceiptUpdate, s: WriteSessionDep, today: TodayDep, version: VersionDep = None
) -> ReceiptDetail:
    out = services.update_receipt(s, id, data, today=today, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除到账，分配一起删除",
    responses=problem_responses("not_found", "version_conflict", "validation_error", "busy"),
)
def delete_receipt(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_receipt(s, id, expected_version=version)
    s.commit()
