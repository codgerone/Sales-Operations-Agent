"""命令行入口：`sales-ops check` 检查运行环境；`sales-ops seed-demo` 写入演示项目；
`sales-ops serve` 启动业务台账 API。

退出码区分失败类型，供脚本判断；输出供人阅读。
"""

import argparse
import platform

import uvicorn
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import ArgumentError, OperationalError, ProgrammingError

from sales_ops.api.app import create_app
from sales_ops.config import Settings, mask_url
from sales_ops.db import alembic_config, create_engine_from, make_session_factory
from sales_ops.ledger.audit import skip_audit
from sales_ops.ledger.demo import DEMO_PROJECT_CODE, seed_demo

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_DB_UNREACHABLE = 2
EXIT_MIGRATION = 3

SERVE_HOST = "127.0.0.1"  # 只监听本机：没有鉴权（V10.4 部署前加）
DEFAULT_PORT = 8000

CONFIG_HINT = "复制 .env.example 为 .env，或设置环境变量 DATABASE_URL"


def _line(label: str, value: str) -> None:
    print(f"{label}：{value}")


def check() -> int:
    _line("Python 版本", platform.python_version())

    try:
        settings = Settings()
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]).upper() for err in exc.errors())
        _line("配置", f"缺失或无效：{names}。{CONFIG_HINT}")
        return EXIT_CONFIG

    url = settings.database_url.get_secret_value()
    try:
        masked = mask_url(url)
        engine = create_engine_from(url)
    except ArgumentError as exc:
        _line("配置", f"DATABASE_URL 无效：{exc}。{CONFIG_HINT}")
        return EXIT_CONFIG
    _line("数据库地址", masked)
    if settings.openrouter_api_key:
        _line("LLM", f"已配置，模型为 {settings.llm_model}")
    else:
        _line("LLM", "未配置（OPENROUTER_API_KEY）。业务台账不受影响")

    try:
        with engine.connect() as conn:
            server_version = conn.execute(text("SHOW server_version")).scalar()
            current = set(MigrationContext.configure(conn).get_current_heads())
    except OperationalError as exc:
        _line("数据库连接", f"失败：{str(exc.orig).strip()}")
        return EXIT_DB_UNREACHABLE
    finally:
        engine.dispose()
    _line("数据库连接", f"正常（PostgreSQL {server_version}）")

    latest = set(ScriptDirectory.from_config(alembic_config(url)).get_heads())
    if current != latest:
        _line(
            "迁移版本",
            f"不是最新（当前 {', '.join(sorted(current)) or '未执行任何迁移'}，"
            f"最新 {', '.join(sorted(latest))}）。执行 uv run alembic upgrade head",
        )
        return EXIT_MIGRATION
    _line("迁移版本", f"{', '.join(sorted(current))}（最新）")
    return EXIT_OK


def seed_demo_command() -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]).upper() for err in exc.errors())
        _line("配置", f"缺失或无效：{names}。{CONFIG_HINT}")
        return EXIT_CONFIG

    engine = create_engine_from(settings.database_url.get_secret_value())
    try:
        with make_session_factory(engine)() as s, s.begin():
            skip_audit(s)  # 演示数据不是业务上的写入
            written = seed_demo(s)
    except OperationalError as exc:
        _line("数据库连接", f"失败：{str(exc.orig).strip()}")
        return EXIT_DB_UNREACHABLE
    except ProgrammingError as exc:
        _line("数据库结构", f"不可用（{str(exc.orig).strip()}）。执行 uv run alembic upgrade head")
        return EXIT_MIGRATION
    finally:
        engine.dispose()

    if written is None:
        _line("演示项目", f"{DEMO_PROJECT_CODE} 已存在，跳过")
        return EXIT_OK
    _line("演示项目", f"{DEMO_PROJECT_CODE} 已写入，共 {written.total()} 行")
    for table, n in written.items():
        print(f"  {table}: {n}")
    return EXIT_OK


def serve(port: int) -> int:
    """先做 check 的全部检查，通过后启动 API；检查失败时退出码与 check 相同。"""
    code = check()
    if code != EXIT_OK:
        return code

    _line("API 文档页", f"http://{SERVE_HOST}:{port}/docs")
    uvicorn.run(create_app(Settings()), host=SERVE_HOST, port=port)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sales-ops", description="Sales Operations Agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="检查配置、数据库连接与迁移版本")
    commands.add_parser("seed-demo", help=f"写入演示项目 {DEMO_PROJECT_CODE}（已存在时跳过）")
    serve_parser = commands.add_parser("serve", help=f"启动业务台账 API（只监听 {SERVE_HOST}）")
    serve_parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="端口，默认 8000")
    args = parser.parse_args(argv)

    if args.command == "check":
        return check()
    if args.command == "seed-demo":
        return seed_demo_command()
    if args.command == "serve":
        return serve(args.port)
    parser.error(f"未知命令：{args.command}")
    return EXIT_CONFIG
