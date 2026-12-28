"""代码表：国家、币种。只读，数据由迁移写入。"""

from typing import Annotated

from fastapi import APIRouter, Query

from sales_ops.api.deps import PageDep, SessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries
from sales_ops.ledger.schemas import CountryOut, CurrencyOut, Page

router = APIRouter(tags=["代码表"])


@router.get(
    "/countries", summary="国家列表（ISO 3166-1）", responses=problem_responses("validation_error")
)
def list_countries(
    s: SessionDep,
    page: PageDep,
    q: Annotated[str | None, Query(description="代码或名称包含")] = None,
) -> Page[CountryOut]:
    return queries.list_countries(s, q=q, limit=page.limit, offset=page.offset)


@router.get(
    "/currencies", summary="币种列表（ISO 4217）", responses=problem_responses("validation_error")
)
def list_currencies(
    s: SessionDep,
    page: PageDep,
    q: Annotated[str | None, Query(description="代码或名称包含")] = None,
) -> Page[CurrencyOut]:
    return queries.list_currencies(s, q=q, limit=page.limit, offset=page.offset)
