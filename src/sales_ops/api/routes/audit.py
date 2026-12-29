"""审计：按时间列出最近的写入，或查一条记录的历史（规则 9.5）。只读。"""

from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.exceptions import RequestValidationError

from sales_ops.api.deps import PageDep, SessionDep, TimezoneDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries
from sales_ops.ledger.audit import AUDITED_ROOTS
from sales_ops.ledger.schemas import AuditOperationOut, Page

router = APIRouter(prefix="/audit", tags=["审计"])

AuditTable = StrEnum("AuditTable", [(table, table) for table in AUDITED_ROOTS])


@router.get(
    "/operations",
    summary="最近的写入；或一条记录的历史（已删除的也能查，子记录的变化包含在内）",
    responses=problem_responses("validation_error"),
)
def list_audit_operations(
    s: SessionDep,
    page: PageDep,
    timezone: TimezoneDep,
    table: Annotated[AuditTable | None, Query(description="记录的种类；与 id 一起填")] = None,
    id: Annotated[int | None, Query(description="记录的 id；与 table 一起填")] = None,
) -> Page[AuditOperationOut]:
    if (table is None) != (id is None):
        missing = "table" if table is None else "id"
        raise RequestValidationError(
            [{"loc": ("query", missing), "msg": "table 与 id 要同时填写", "type": "missing"}]
        )
    record = None if table is None else (table.value, id)
    return queries.list_audit_operations(
        s, record=record, timezone=timezone, limit=page.limit, offset=page.offset
    )
