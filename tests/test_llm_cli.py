"""演示任务、按任务统计与两条命令。用假提供方，不联网。"""

from decimal import Decimal

import pytest
from llm_fakes import FakeProvider, completion

from sales_ops import cli
from sales_ops.config import Settings
from sales_ops.llm.client import LLMClient
from sales_ops.llm.demo import RECEIPT_NOTICE, SAMPLES
from sales_ops.llm.errors import ErrorKind, LLMError
from sales_ops.llm.schema import output_schema
from sales_ops.llm.stats import stats_by_task

NOTICE = {
    "payer": "Lumen Metering Demo Ltd.",
    "received_on": "2026-10-12",
    "currency": "USD",
    "amount": "12350.00",
    "bank_ref": "FT-DEMO-20261012-0001",
}
SETTINGS = Settings(database_url="postgresql+psycopg://unused", _env_file=None)


@pytest.fixture
def script(monkeypatch, sessions):
    """给 llm-demo 换上按剧本返回的提供方。"""

    def _script(*steps, **options):
        client = LLMClient(FakeProvider(*steps, **options), sessions, "test/model")
        monkeypatch.setattr(cli, "create_client", lambda settings, factory: client)

    return _script


@pytest.fixture
def demo(sessions, capsys):
    def _demo(sample="full", refresh=False) -> tuple[int, str]:
        code = cli.llm_demo(SETTINGS, sessions, sample=sample, refresh=refresh)
        return code, capsys.readouterr().out

    return _demo


def test_demo_schema_follows_the_rules():
    output_schema(RECEIPT_NOTICE.output)
    assert "流水号" in SAMPLES["full"] and "流水号" not in SAMPLES["no-ref"]


def test_demo_output(script, demo):
    script(completion(NOTICE, cost=0.0012), completion({**NOTICE, "bank_ref": None}))
    code, out = demo()
    assert code == cli.EXIT_OK
    for line in (
        "付款人：Lumen Metering Demo Ltd.",
        "到账日期：2026-10-12",
        "币种：USD",
        "金额：12350.00",
        "流水号：FT-DEMO-20261012-0001",
        "花费：0.001200 美元",
        "token：输入 100，输出 40",
    ):
        assert line in out
    assert "调用了模型" in out

    code, out = demo()
    assert code == cli.EXIT_OK
    assert "来源：缓存" in out and "花费：0\n" in out
    assert "流水号：原文没有" in demo(sample="no-ref")[1]


def test_demo_failures_have_their_own_exit_code(script, demo):
    script(ErrorKind.AUTH_FAILED)
    code, out = demo()
    assert code == cli.EXIT_LLM
    assert "密钥无效" in out and "llm_call" in out

    script(configured=False)
    code, out = demo()
    assert code == cli.EXIT_LLM
    assert "没有配置 LLM 密钥" in out and "OPENROUTER_API_KEY" in out


def test_stats_by_task(sessions, session, capsys):
    """按验收步骤 2–6 的顺序，外加一次重试与一次中断；另一个任务分开统计。"""
    bad = {**NOTICE, "amount": "12,350.00"}
    provider = FakeProvider(
        completion(NOTICE, cost=0.001),
        completion({**NOTICE, "bank_ref": None}, cost=0.002),
        completion(NOTICE, cost=0.003),
        ErrorKind.AUTH_FAILED,
        completion(bad, cost=0.004),
        completion(NOTICE, cost=0.005),
        KeyboardInterrupt(),
    )
    client = LLMClient(provider, sessions, "test/model")
    client.run(RECEIPT_NOTICE, SAMPLES["full"])
    client.run(RECEIPT_NOTICE, SAMPLES["full"])
    client.run(RECEIPT_NOTICE, SAMPLES["no-ref"])
    client.run(RECEIPT_NOTICE, SAMPLES["full"], refresh=True)
    with pytest.raises(LLMError):
        client.run(RECEIPT_NOTICE, SAMPLES["full"], refresh=True)
    client.run(RECEIPT_NOTICE, SAMPLES["full"], refresh=True)
    with pytest.raises(KeyboardInterrupt):
        client.run(RECEIPT_NOTICE, SAMPLES["full"], refresh=True)

    (stats,) = stats_by_task(session)
    assert stats.task == "demo_receipt_notice"
    assert (stats.calls, stats.succeeded, stats.cached, stats.unfinished) == (7, 4, 1, 1)
    assert stats.failed == {"auth_failed": 1}
    assert stats.attempts == 6
    assert (stats.input_tokens, stats.output_tokens) == (500, 200)
    assert stats.cost_usd == Decimal("0.015")

    assert cli.llm_stats(SETTINGS, sessions) == cli.EXIT_OK
    out = capsys.readouterr().out
    for line in (
        "demo_receipt_notice：7 次调用",
        "成功调用模型：4",
        "命中缓存：1",
        "失败，密钥无效（auth_failed）：1",
        "未完成（程序中断）：1",
        "发出的请求：6",
        "花费：0.015000 美元",
    ):
        assert line in out


def test_stats_without_records(sessions, capsys):
    assert cli.llm_stats(SETTINGS, sessions) == cli.EXIT_OK
    assert "还没有" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["llm-demo", "llm-stats"])
def test_commands_without_tables(command, empty_migrations_database, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", empty_migrations_database)
    monkeypatch.setattr(cli, "Settings", lambda: Settings(_env_file=None))
    assert cli.main([command]) == cli.EXIT_MIGRATION
    assert "alembic upgrade head" in capsys.readouterr().out
