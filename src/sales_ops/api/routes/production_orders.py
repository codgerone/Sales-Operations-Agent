"""生产订单：详情、登记、修改、删除。明细与分配随生产订单一起提交（规则 8.4）。"""

from fastapi import APIRouter

from sales_ops.api.deps import SessionDep, TodayDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import (
    ProductionOrderCreate,
    ProductionOrderDetail,
    ProductionOrderUpdate,
)

router = APIRouter(prefix="/production-orders", tags=["生产订单"])

WRITE_ERRORS = (
    "validation_error",
    "children_required",
    "actual_date_in_future",
    "reference_not_found",
    "cross_project_batch",
    "production_product_mismatch",
    "production_allocation_mismatch",
    "batch_line_over_produced",
    "duplicate",
    "constraint_violation",
    "busy",
)


@router.get(
    "/{id}",
    summary="生产订单详情（带明细与分配）",
    responses=problem_responses("not_found", "validation_error"),
)
def get_production_order(id: int, s: SessionDep) -> ProductionOrderDetail:
    return queries.get_production_order(s, id)


@router.post(
    "",
    status_code=201,
    summary="登记生产订单及其明细与分配",
    responses=problem_responses(*WRITE_ERRORS),
)
def create_production_order(
    data: ProductionOrderCreate, s: WriteSessionDep, today: TodayDep
) -> ProductionOrderDetail:
    out = services.create_production_order(s, data, today=today)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改生产订单；传 lines 时整体替换明细与分配",
    responses=problem_responses(
        "not_found", "version_conflict", "ownership_immutable", *WRITE_ERRORS
    ),
)
def update_production_order(
    id: int,
    data: ProductionOrderUpdate,
    s: WriteSessionDep,
    today: TodayDep,
    version: VersionDep = None,
) -> ProductionOrderDetail:
    out = services.update_production_order(s, id, data, today=today, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除生产订单，明细与分配一起删除",
    responses=problem_responses("not_found", "version_conflict", "validation_error", "busy"),
)
def delete_production_order(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_production_order(s, id, expected_version=version)
    s.commit()
