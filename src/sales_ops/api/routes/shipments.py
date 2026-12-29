"""出运：详情、登记、修改、删除。批次随出运一起提交（规则 8.2、8.7、8.10）。"""

from fastapi import APIRouter

from sales_ops.api.deps import SessionDep, TodayDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import ShipmentCreate, ShipmentDetail, ShipmentUpdate

router = APIRouter(prefix="/shipments", tags=["出运"])

WRITE_ERRORS = (
    "validation_error",
    "children_required",
    "actual_date_in_future",
    "reference_not_found",
    "cross_project_batch",
    "delivery_date_not_d_group",
    "customs_date_not_ddp",
    "delivery_steps_out_of_order",
    "duplicate",
    "constraint_violation",
    "busy",
)


@router.get(
    "/{id}",
    summary="出运详情（带批次）",
    responses=problem_responses("not_found", "validation_error"),
)
def get_shipment(id: int, s: SessionDep) -> ShipmentDetail:
    return queries.get_shipment(s, id)


@router.post(
    "", status_code=201, summary="登记出运及其批次", responses=problem_responses(*WRITE_ERRORS)
)
def create_shipment(data: ShipmentCreate, s: WriteSessionDep, today: TodayDep) -> ShipmentDetail:
    out = services.create_shipment(s, data, today=today)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改出运；传 batches 时整体替换批次",
    responses=problem_responses(
        "not_found", "version_conflict", "ownership_immutable", *WRITE_ERRORS
    ),
)
def update_shipment(
    id: int, data: ShipmentUpdate, s: WriteSessionDep, today: TodayDep, version: VersionDep = None
) -> ShipmentDetail:
    out = services.update_shipment(s, id, data, today=today, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除出运，批次的出运记录一起删除",
    responses=problem_responses("not_found", "version_conflict", "validation_error", "busy"),
)
def delete_shipment(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_shipment(s, id, expected_version=version)
    s.commit()
