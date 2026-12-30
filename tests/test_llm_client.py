"""调用层：缓存、校验、重试、记录。假提供方按剧本返回，不联网。"""

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from llm_fakes import FakeProvider, completion
from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from sales_ops.db import create_engine_from, make_session_factory
from sales_ops.ledger import models as ledger
from sales_ops.ledger.audit import skip_audit
from sales_ops.llm.client import LLMClient, LLMTask
from sales_ops.llm.errors import ErrorKind, LLMError
from sales_ops.llm.models import LLMAttempt, LLMCall
from sales_ops.llm.schema import SchemaError


class Notice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payer: str
    bank_ref: str | None

    @field_validator("payer")
    @classmethod
    def _no_digits(cls, value: str) -> str:
        if any(c.isdigit() for c in value):
            raise ValueError("不能含数字")
        return value


TASK = LLMTask(
    name="notice",
    prompt_version="1",
    system="提取字段",
    output=Notice,
    reasoning_effort="low",
    max_tokens=1000,
)
GOOD = {"payer": "Acme", "bank_ref": None}
BAD = {"payer": "Acme 1"}


@pytest.fixture
def sessions(session: Session) -> sessionmaker[Session]:
    """绑定到测试连接的会话工厂：提交只释放保存点，测试结束时回滚。"""
    return sessionmaker(
        bind=session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def make(sessions):
    def _make(*script: Any, model: str = "test/model", **options: Any):
        provider = FakeProvider(*script, **options)
        return LLMClient(provider, sessions, model), provider

    return _make


def _calls(session: Session) -> list[LLMCall]:
    return list(session.scalars(select(LLMCall).order_by(LLMCall.id)))


def _attempts(session: Session) -> list[LLMAttempt]:
    return list(session.scalars(select(LLMAttempt).order_by(LLMAttempt.id)))


# ---------- 成功与重试 ----------


def test_valid_at_first(make, session):
    client, provider = make(completion(GOOD, cost=0.002))
    result = client.run(TASK, "通知全文")
    assert result.data == Notice(payer="Acme", bank_ref=None)
    assert (result.attempts, result.cost_usd) == (1, Decimal("0.002"))
    assert (result.input_tokens, result.output_tokens) == (100, 40)

    (call,), (attempt,) = _calls(session), _attempts(session)
    assert result.call_id == call.id == attempt.call_id
    assert (call.task, call.prompt_version, call.outcome) == ("notice", "1", "ok")
    assert (attempt.attempt_no, attempt.outcome, attempt.error_detail) == (1, "ok", None)
    assert attempt.request == provider.sent[0]
    assert attempt.request["messages"][1] == {"role": "user", "content": "通知全文"}
    assert attempt.response == completion(GOOD, cost=0.002)
    assert (attempt.model, attempt.served_model) == ("test/model", "test/model-0101")
    assert (attempt.served_by, attempt.reasoning_tokens) == ("TestHost", 25)
    assert attempt.duration_ms >= 0


@pytest.mark.parametrize("bad", [BAD, "不是 JSON", {**GOOD, "extra": 1}])
def test_invalid_output_is_retried_with_problems(make, session, bad):
    first = completion(bad, cost=0.002)
    client, provider = make(first, completion(GOOD, cost=0.003))
    result = client.run(TASK, "u")
    assert result.data.payer == "Acme"
    assert (result.attempts, result.cost_usd) == (2, Decimal("0.005"))

    before, after = (sent["messages"] for sent in provider.sent)
    assert after[:2] == before
    said = first["choices"][0]["message"]["content"]
    assert after[2] == {"role": "assistant", "content": said}
    assert after[3]["role"] == "user" and "原文没有写的仍填 null" in after[3]["content"]
    rest = [{k: v for k, v in sent.items() if k != "messages"} for sent in provider.sent]
    assert rest[0] == rest[1]

    (call,) = _calls(session)
    one, two = _attempts(session)
    assert call.outcome == "ok"
    assert [(a.attempt_no, a.outcome) for a in (one, two)] == [(1, "invalid_output"), (2, "ok")]
    assert one.error_detail in after[3]["content"]


def test_problem_list_names_each_field(make, session):
    client, _ = make(completion(BAD), completion(GOOD))
    client.run(TASK, "u")
    lines = _attempts(session)[0].error_detail.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("- payer：") and "不能含数字" in lines[0]
    assert lines[1].startswith("- bank_ref：")


def test_invalid_twice_fails(make, session):
    client, provider = make(completion(BAD), completion(BAD))
    with pytest.raises(LLMError) as exc:
        client.run(TASK, "u")
    assert exc.value.kind is ErrorKind.INVALID_OUTPUT
    assert len(provider.sent) == 2
    (call,) = _calls(session)
    assert (call.id, call.outcome) == (exc.value.call_id, "invalid_output")
    assert [a.outcome for a in _attempts(session)] == ["invalid_output"] * 2


# ---------- 其他失败 ----------


OTHER_KINDS = [
    k for k in ErrorKind if k not in (ErrorKind.NOT_CONFIGURED, ErrorKind.INVALID_OUTPUT)
]


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_other_failures_are_not_retried(make, session, kind):
    client, provider = make(kind)
    with pytest.raises(LLMError) as exc:
        client.run(TASK, "u")
    assert (exc.value.kind, exc.value.detail) == (kind, "剧本中的失败")
    assert len(provider.sent) == 1
    (call,), (attempt,) = _calls(session), _attempts(session)
    assert call.outcome == attempt.outcome == kind
    assert (attempt.response, attempt.cost_usd) == (None, None)


def test_truncated_output_is_not_parsed_and_its_cost_is_kept(make, session):
    """内容恰好是合格的 JSON 也不能用：停止原因说明它没写完。"""
    client, _ = make(completion(GOOD, finish_reason="length", cost=0.004))
    with pytest.raises(LLMError) as exc:
        client.run(TASK, "u")
    assert exc.value.kind is ErrorKind.TRUNCATED
    assert _attempts(session)[0].cost_usd == Decimal("0.004")


def test_failure_on_retry_is_reported_as_itself(make, session):
    client, _ = make(completion(BAD), ErrorKind.RATE_LIMITED)
    with pytest.raises(LLMError) as exc:
        client.run(TASK, "u")
    assert exc.value.kind is ErrorKind.RATE_LIMITED
    assert _calls(session)[0].outcome == "rate_limited"


def test_not_configured_leaves_no_record(make, session):
    client, provider = make(configured=False)
    with pytest.raises(LLMError) as exc:
        client.run(TASK, "u")
    assert (exc.value.kind, exc.value.call_id) == (ErrorKind.NOT_CONFIGURED, None)
    assert provider.sent == [] and _calls(session) == []


def test_bad_schema_is_a_program_error(make, session):
    class Loose(BaseModel):
        payer: str

    client, provider = make()
    task = LLMTask("t", "1", "s", Loose, reasoning_effort="low", max_tokens=10)
    with pytest.raises(SchemaError):
        client.run(task, "u")
    assert provider.sent == [] and _calls(session) == []


# ---------- 缓存 ----------


def test_same_request_is_answered_from_cache(make, session):
    client, provider = make(completion(GOOD))
    first = client.run(TASK, "u")
    second, third = client.run(TASK, "u"), client.run(TASK, "u")
    assert len(provider.sent) == 1
    assert (first.cached, second.cached, third.cached) == (False, True, True)
    assert second.data == first.data
    assert (second.attempts, second.cost_usd, second.input_tokens) == (0, 0, 0)

    (attempt,) = _attempts(session)
    calls = _calls(session)
    assert [c.outcome for c in calls] == ["ok"] * 3
    assert [c.cached_attempt_id for c in calls] == [None, attempt.id, attempt.id]
    assert len({c.cache_key for c in calls}) == 1


def test_cache_works_without_key(make):
    make(completion(GOOD))[0].run(TASK, "u")
    assert make(configured=False)[0].run(TASK, "u").cached


def test_result_of_a_retry_is_cached(make, session):
    client, provider = make(completion(BAD), completion(GOOD))
    client.run(TASK, "u")
    assert client.run(TASK, "u").cached
    assert len(provider.sent) == 2
    assert _calls(session)[1].cached_attempt_id == _attempts(session)[1].id


class Described(Notice):
    __doc__ = None
    payer: str = Field(description="付款人")


@pytest.mark.parametrize(
    ("task", "user", "options"),
    [
        (TASK, "另一份通知", {}),
        (replace(TASK, system="换了提示词"), "u", {}),
        (replace(TASK, output=create_model("Notice", __base__=Described)), "u", {}),
        (replace(TASK, reasoning_effort="high"), "u", {}),
        (replace(TASK, max_tokens=2000), "u", {}),
        (replace(TASK, temperature=0.0), "u", {}),
        (TASK, "u", {"model": "other/model"}),
        (TASK, "u", {"data_collection": "allow"}),
    ],
    ids=["输入", "提示词", "Schema", "推理强度", "长度上限", "温度", "模型", "服务方限制"],
)
def test_any_change_in_the_request_misses(make, task, user, options):
    make(completion(GOOD))[0].run(TASK, "u")
    client, provider = make(completion(GOOD), **options)
    assert not client.run(task, user).cached
    assert len(provider.sent) == 1


def test_task_name_and_version_are_not_part_of_the_key(make):
    client, _ = make(completion(GOOD))
    client.run(TASK, "u")
    assert client.run(replace(TASK, name="x", prompt_version="2"), "u").cached


@pytest.mark.parametrize("failure", [[ErrorKind.TIMEOUT], [completion(BAD), completion(BAD)]])
def test_failures_are_not_cached(make, failure):
    client, _ = make(*failure, completion(GOOD))
    with pytest.raises(LLMError):
        client.run(TASK, "u")
    assert not client.run(TASK, "u").cached


def test_stricter_validation_ignores_old_result(make):
    """校验器变严、Schema 不变：键相同，旧结果不合格，当作没有命中。"""

    class Stricter(Notice):
        __doc__ = None

        @field_validator("payer")
        @classmethod
        def _upper(cls, value: str) -> str:
            if not value.isupper():
                raise ValueError("要大写")
            return value

    stricter = replace(TASK, output=create_model("Notice", __base__=Stricter))
    client, provider = make(completion(GOOD), completion({**GOOD, "payer": "ACME"}))
    client.run(TASK, "u")
    result = client.run(stricter, "u")
    assert (result.cached, result.data.payer) == (False, "ACME")
    assert provider.sent[0] == provider.sent[1]


def test_refresh_calls_again_and_becomes_the_latest(make):
    newer = {**GOOD, "payer": "Acme GmbH"}
    client, provider = make(completion(GOOD), completion(newer))
    client.run(TASK, "u")
    assert client.run(TASK, "u", refresh=True).data.payer == "Acme GmbH"
    assert client.run(TASK, "u").data.payer == "Acme GmbH"
    assert len(provider.sent) == 2


# ---------- 记录 ----------


def test_interrupted_call_is_left_unfinished(make, session):
    """第一次尝试花了钱，第二次发出后程序中断：调用与第一次尝试都在，结果为空。"""
    client, _ = make(completion(BAD, cost=0.002), KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        client.run(TASK, "u")
    (call,), (attempt,) = _calls(session), _attempts(session)
    assert call.outcome is None
    assert (attempt.outcome, attempt.cost_usd) == ("invalid_output", Decimal("0.002"))


def test_nul_characters_do_not_block_the_record(make, session):
    client, provider = make(completion(json.dumps({**GOOD, "payer": "A\x00"})))
    assert client.run(TASK, "x\x00y").data.payer == "A\x00"
    assert provider.sent[0]["messages"][1]["content"] == "x\x00y"
    assert _attempts(session)[0].request["messages"][1]["content"] == "x\ufffdy"


@pytest.fixture
def committed_engine(concurrency_database_url: str):
    engine: Engine = create_engine_from(concurrency_database_url)
    yield engine
    engine.dispose()


def test_record_survives_business_rollback(committed_engine):
    """业务事务回滚，调用记录仍在：两个独立的连接，真实提交。"""
    sessions = make_session_factory(committed_engine)
    client = LLMClient(FakeProvider(completion(GOOD)), sessions, "test/model")
    with sessions() as business:
        skip_audit(business)
        business.add(ledger.Customer(name="回滚的客户", country="DEU"))
        business.flush()
        call_id = client.run(TASK, "u").call_id
        business.rollback()

    with sessions() as s:
        lost = select(func.count()).select_from(ledger.Customer).filter_by(name="回滚的客户")
        assert s.scalar(lost) == 0
        assert s.get(LLMCall, call_id).outcome == "ok"
        assert s.scalar(select(LLMAttempt.outcome).filter_by(call_id=call_id)) == "ok"
