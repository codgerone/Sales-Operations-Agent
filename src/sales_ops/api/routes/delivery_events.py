"""交付事件：安装完成、上线投运、验收，按订单批次记录，每批每种一次（规则 8.5、8.6）。"""

from fastapi import APIRouter

from sales_ops.api.deps import SessionDep, TodayDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import DeliveryEventCreate, DeliveryEventOut, DeliveryEventUpdate

router = APIRouter(prefix="/delivery-events", tags=["交付事件"])

WRITE_ERRORS = (
    "validation_error",
    "actual_date_in_future",
    "reference_not_found",
    "delivery_steps_out_of_order",
    "duplicate",
    "constraint_violation",
    "busy",
)


@router.get(
    "/{id}",
    summary="交付事件详情",
    responses=problem_responses("not_found", "validation_error"),
)
def get_delivery_event(id: int, s: SessionDep) -> DeliveryEventOut:
    return queries.get_delivery_event(s, id)


@router.post(
    "", status_code=201, summary="登记交付事件", responses=problem_responses(*WRITE_ERRORS)
)
def create_delivery_event(
    data: DeliveryEventCreate, s: WriteSessionDep, today: TodayDep
) -> DeliveryEventOut:
    out = services.create_delivery_event(s, data, today=today)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改交付事件（日期、编号、备注）",
    responses=problem_responses(
        "not_found", "version_conflict", "ownership_immutable", *WRITE_ERRORS
    ),
)
def update_delivery_event(
    id: int,
    data: DeliveryEventUpdate,
    s: WriteSessionDep,
    today: TodayDep,
    version: VersionDep = None,
) -> DeliveryEventOut:
    out = services.update_delivery_event(s, id, data, today=today, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除交付事件",
    responses=problem_responses("not_found", "version_conflict", "validation_error", "busy"),
)
def delete_delivery_event(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_delivery_event(s, id, expected_version=version)
    s.commit()
