"""命令行入口：`sales-ops check` 检查运行环境；`sales-ops seed-demo` 写入演示项目；
`sales-ops serve` 启动业务台账 API；`sales-ops llm-demo` 真实调用一次 LLM；
`sales-ops llm-stats` 按任务统计 LLM 调用。

退出码区分失败类型，供脚本判断；输出供人阅读。
"""

import argparse
import platform
from collections.abc import Callable
from decimal import Decimal
from functools import partial

import uvicorn
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import ArgumentError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from sales_ops.api.app import create_app
from sales_ops.config import Settings, mask_url
from sales_ops.db import alembic_config, create_engine_from, make_session_factory
from sales_ops.ledger.audit import skip_audit
from sales_ops.ledger.demo import DEMO_PROJECT_CODE, seed_demo
from sales_ops.llm.client import create_client
from sales_ops.llm.demo import RECEIPT_NOTICE, SAMPLES
from sales_ops.llm.errors import LABELS, ErrorKind, LLMError
from sales_ops.llm.stats import stats_by_task

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_DB_UNREACHABLE = 2
EXIT_MIGRATION = 3
EXIT_LLM = 4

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


def _with_database(action: Callable[[Settings, sessionmaker[Session]], int]) -> int:
    """读取配置、准备会话工厂后执行 action；配置与数据库的错误转换为提示与退出码。"""
    try:
        settings = Settings()
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]).upper() for err in exc.errors())
        _line("配置", f"缺失或无效：{names}。{CONFIG_HINT}")
        return EXIT_CONFIG

    engine = create_engine_from(settings.database_url.get_secret_value())
    try:
        return action(settings, make_session_factory(engine))
    except OperationalError as exc:
        _line("数据库连接", f"失败：{str(exc.orig).strip()}")
        return EXIT_DB_UNREACHABLE
    except ProgrammingError as exc:
        _line("数据库结构", f"不可用（{str(exc.orig).strip()}）。执行 uv run alembic upgrade head")
        return EXIT_MIGRATION
    finally:
        engine.dispose()


def seed_demo_command(settings: Settings, sessions: sessionmaker[Session]) -> int:
    with sessions() as s, s.begin():
        skip_audit(s)  # 演示数据不是业务上的写入
        written = seed_demo(s)
    if written is None:
        _line("演示项目", f"{DEMO_PROJECT_CODE} 已存在，跳过")
        return EXIT_OK
    _line("演示项目", f"{DEMO_PROJECT_CODE} 已写入，共 {written.total()} 行")
    for table, n in written.items():
        print(f"  {table}: {n}")
    return EXIT_OK


def llm_demo(
    settings: Settings, sessions: sessionmaker[Session], *, sample: str, refresh: bool
) -> int:
    print(f"{SAMPLES[sample]}\n")
    try:
        result = create_client(settings, sessions).run(
            RECEIPT_NOTICE, SAMPLES[sample], refresh=refresh
        )
    except LLMError as exc:
        _line("LLM 调用失败", str(exc))
        if exc.kind is ErrorKind.NOT_CONFIGURED:
            print("在 .env 中填写 OPENROUTER_API_KEY")
        else:
            _line("调用记录", f"llm_call {exc.call_id}")
        return EXIT_LLM

    notice = result.data
    for label, value in (
        ("付款人", notice.payer),
        ("到账日期", notice.received_on),
        ("币种", notice.currency),
        ("金额", notice.amount),
        ("流水号", notice.bank_ref),
    ):
        _line(label, "原文没有" if value is None else str(value))
    print()
    if result.cached:
        _line("来源", "缓存，没有调用模型")
    else:
        _line("来源", f"调用了模型 {settings.llm_model}，发出 {result.attempts} 次请求")
        _line("token", f"输入 {result.input_tokens}，输出 {result.output_tokens}")
        _line("耗时", f"{result.duration_ms / 1000:.1f} 秒")
    _line("花费", _usd(result.cost_usd))
    _line("调用记录", f"llm_call {result.call_id}")
    return EXIT_OK


def llm_stats(settings: Settings, sessions: sessionmaker[Session]) -> int:
    with sessions() as s:
        found = stats_by_task(s)
    if not found:
        print("还没有 LLM 调用记录")
    for t in found:
        _line(t.task, f"{t.calls} 次调用")
        print(f"  成功调用模型：{t.succeeded}")
        print(f"  命中缓存：{t.cached}")
        for kind, n in t.failed.items():
            print(f"  失败，{LABELS[ErrorKind(kind)]}（{kind}）：{n}")
        if t.unfinished:
            print(f"  未完成（程序中断）：{t.unfinished}")
        print(f"  发出的请求：{t.attempts}")
        if t.attempts:
            average = t.duration_ms / t.attempts / 1000
            print(f"  token：输入 {t.input_tokens}，输出 {t.output_tokens}")
            print(f"  平均耗时：{average:.1f} 秒")
        print(f"  花费：{_usd(t.cost_usd)}")
    return EXIT_OK


def _usd(amount: Decimal) -> str:
    return f"{amount:.6f} 美元" if amount else "0"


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
    demo_parser = commands.add_parser(
        "llm-demo", help="真实调用一次 LLM：从虚构的到账通知中提取字段（有少量花费）"
    )
    demo_parser.add_argument(
        "--sample", choices=list(SAMPLES), default="full", help="哪一段通知；no-ref 没有流水号"
    )
    demo_parser.add_argument("--refresh", action="store_true", help="不用缓存，重新调用")
    commands.add_parser("llm-stats", help="按任务统计 LLM 调用的次数、token、花费与耗时")
    args = parser.parse_args(argv)

    if args.command == "check":
        return check()
    if args.command == "seed-demo":
        return _with_database(seed_demo_command)
    if args.command == "serve":
        return serve(args.port)
    if args.command == "llm-demo":
        return _with_database(partial(llm_demo, sample=args.sample, refresh=args.refresh))
    if args.command == "llm-stats":
        return _with_database(llm_stats)
    parser.error(f"未知命令：{args.command}")
    return EXIT_CONFIG
