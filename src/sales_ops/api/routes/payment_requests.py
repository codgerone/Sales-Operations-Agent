"""请款：详情、登记、修改、删除。一个节点可以请款多次（规则 7.8）。"""

from fastapi import APIRouter

from sales_ops.api.deps import SessionDep, TodayDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import PaymentRequestCreate, PaymentRequestOut, PaymentRequestUpdate

router = APIRouter(prefix="/payment-requests", tags=["请款"])

WRITE_ERRORS = (
    "validation_error",
    "actual_date_in_future",
    "reference_not_found",
    "constraint_violation",
    "busy",
)


@router.get(
    "/{id}",
    summary="请款详情",
    responses=problem_responses("not_found", "validation_error"),
)
def get_payment_request(id: int, s: SessionDep) -> PaymentRequestOut:
    return queries.get_payment_request(s, id)


@router.post("", status_code=201, summary="登记请款", responses=problem_responses(*WRITE_ERRORS))
def create_payment_request(
    data: PaymentRequestCreate, s: WriteSessionDep, today: TodayDep
) -> PaymentRequestOut:
    out = services.create_payment_request(s, data, today=today)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改请款",
    responses=problem_responses(
        "not_found", "version_conflict", "ownership_immutable", *WRITE_ERRORS
    ),
)
def update_payment_request(
    id: int,
    data: PaymentRequestUpdate,
    s: WriteSessionDep,
    today: TodayDep,
    version: VersionDep = None,
) -> PaymentRequestOut:
    out = services.update_payment_request(s, id, data, today=today, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除请款",
    responses=problem_responses("not_found", "version_conflict", "validation_error", "busy"),
)
def delete_payment_request(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_payment_request(s, id, expected_version=version)
    s.commit()
