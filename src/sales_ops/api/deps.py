"""路由函数的依赖：数据库会话、"今天"与分页参数。测试中用 `app.dependency_overrides` 替换前两个。"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, Query, Request
from sqlalchemy.orm import Session

from sales_ops.ledger.audit import start_audit
from sales_ops.ledger.vocab import AuditPath


def get_session(request: Request) -> Iterator[Session]:
    """一个请求一个 Session。路由函数自己提交；没提交的改动在关闭时回滚。

    不在 yield 之后提交：那时响应可能已经发出，提交失败客户端也收不到。
    """
    with request.app.state.session_factory() as session:
        yield session


def get_timezone(request: Request) -> ZoneInfo:
    """业务时区（BUSINESS_TIMEZONE）。"""
    return request.app.state.timezone


def get_today(request: Request) -> date:
    """按业务时区（BUSINESS_TIMEZONE）取当天的日期，规则 9.1 用它判断"实际"日期是否在未来。"""
    return datetime.now(request.app.state.timezone).date()


SessionDep = Annotated[Session, Depends(get_session)]


def get_write_session(
    s: SessionDep,
    reason: Annotated[
        str | None, Query(max_length=500, description="为什么这样写入，记进审计；可以不填")
    ] = None,
) -> Session:
    """写入接口的会话：审计记录写明是手工登记，以及填写的原因。

    写入接口误用 SessionDep 时，审计的钩子会报错，请求失败。
    """
    start_audit(s, AuditPath.MANUAL, reason)
    return s


WriteSessionDep = Annotated[Session, Depends(get_write_session)]
TodayDep = Annotated[date, Depends(get_today)]
TimezoneDep = Annotated[ZoneInfo, Depends(get_timezone)]


# 修改、删除依据的版本号（规则 9.4）。用查询参数：修改与删除同一种传法，一个响应中有多条记录时
# 也对应得上。
VersionDep = Annotated[
    int | None,
    Query(
        ge=1,
        description="依据的版本号（响应中的 version）。记录之后被改过就拒绝，并返回最新数据；"
        "不填表示不管现在是什么，直接覆盖",
    ),
]


MAX_LIMIT = 100


@dataclass(frozen=True)
class PageParams:
    limit: int
    offset: int


def get_page(
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT, description="每页行数")] = 50,
    offset: Annotated[int, Query(ge=0, description="跳过的行数")] = 0,
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


PageDep = Annotated[PageParams, Depends(get_page)]
