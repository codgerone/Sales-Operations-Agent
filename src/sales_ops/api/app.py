"""应用工厂：`create_app(settings)` 创建 Engine 与 Session 工厂，注册路由与异常处理。

用工厂而不是模块级的 `app`：导入时不连接数据库、不读配置，测试可以用测试库的配置创建应用。
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI

from sales_ops.api.errors import document_problem_responses, register_error_handlers
from sales_ops.api.routes import (
    audit,
    code_tables,
    customers,
    delivery_events,
    documents,
    payment_requests,
    production_orders,
    products,
    projects,
    receipts,
    shipments,
)
from sales_ops.config import Settings
from sales_ops.db import create_engine_from, make_session_factory


def create_app(settings: Settings) -> FastAPI:
    engine = create_engine_from(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title="Sales Operations Agent：业务台账 API",
        version=version("sales-operations-agent"),
        description=(
            "查询项目全貌；登记主数据与事实。错误响应为 RFC 9457（application/problem+json），"
            "`code` 区分错误类型，违反业务规则时 `rule` 为 business-rules.md 中的规则编号。"
        ),
        lifespan=lifespan,
    )
    app.state.session_factory = make_session_factory(engine)
    app.state.timezone = settings.timezone
    register_error_handlers(app)
    for module in (
        projects,
        documents,
        production_orders,
        shipments,
        delivery_events,
        payment_requests,
        receipts,
        customers,
        products,
        code_tables,
        audit,
    ):
        app.include_router(module.router)
    document_problem_responses(app)
    return app
