"""路由函数的依赖：数据库会话与"今天"。测试中用 `app.dependency_overrides` 替换。"""

from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session


def get_session(request: Request) -> Iterator[Session]:
    """一个请求一个 Session。路由函数自己提交；没提交的改动在关闭时回滚。

    不在 yield 之后提交：那时响应可能已经发出，提交失败客户端也收不到。
    """
    with request.app.state.session_factory() as session:
        yield session


def get_today(request: Request) -> date:
    """按业务时区（BUSINESS_TIMEZONE）取当天的日期，规则 9.1 用它判断"实际"日期是否在未来。"""
    return datetime.now(request.app.state.timezone).date()


SessionDep = Annotated[Session, Depends(get_session)]
TodayDep = Annotated[date, Depends(get_today)]
