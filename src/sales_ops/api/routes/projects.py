"""项目：列表、全貌、新建、修改、删除。"""

from typing import Annotated

from fastapi import APIRouter, Query

from sales_ops.api.deps import PageDep, SessionDep, VersionDep, WriteSessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries, services
from sales_ops.ledger.schemas import (
    Page,
    ProjectCreate,
    ProjectDetail,
    ProjectOut,
    ProjectUpdate,
)

router = APIRouter(prefix="/projects", tags=["项目"])


@router.get("", summary="项目列表", responses=problem_responses("validation_error"))
def list_projects(
    s: SessionDep,
    page: PageDep,
    q: Annotated[str | None, Query(description="编号或名称包含")] = None,
) -> Page[ProjectOut]:
    return queries.list_projects(s, q=q, limit=page.limit, offset=page.offset)


@router.get(
    "/{id}",
    summary="项目全貌：合同、订单（含付款节点的应收、已收、未收）、生产订单、出运",
    responses=problem_responses("not_found", "validation_error"),
)
def get_project(id: int, s: SessionDep) -> ProjectDetail:
    return queries.get_project(s, id)


@router.post(
    "",
    status_code=201,
    summary="新建项目",
    responses=problem_responses("validation_error", "duplicate", "constraint_violation", "busy"),
)
def create_project(data: ProjectCreate, s: WriteSessionDep) -> ProjectOut:
    out = services.create_project(s, data)
    s.commit()
    return out


@router.patch(
    "/{id}",
    summary="修改项目（含待补文件 awaiting）",
    responses=problem_responses(
        "not_found",
        "version_conflict",
        "validation_error",
        "duplicate",
        "constraint_violation",
        "busy",
    ),
)
def update_project(
    id: int, data: ProjectUpdate, s: WriteSessionDep, version: VersionDep = None
) -> ProjectOut:
    out = services.update_project(s, id, data, expected_version=version)
    s.commit()
    return out


@router.delete(
    "/{id}",
    status_code=204,
    summary="删除项目（仍有合同、订单或事实时拒绝）",
    responses=problem_responses(
        "not_found", "version_conflict", "still_referenced", "validation_error", "busy"
    ),
)
def delete_project(id: int, s: WriteSessionDep, version: VersionDep = None) -> None:
    services.delete_project(s, id, expected_version=version)
    s.commit()
