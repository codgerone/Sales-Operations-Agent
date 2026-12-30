"""LLM 调用记录两张表的约束：每条约束一个用例，在合法数据上只改一处。"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sales_ops.llm.models import LLMAttempt, LLMCall


def _call(session, **changes) -> LLMCall:
    call = LLMCall(**{"task": "t", "prompt_version": "1", "cache_key": "k", **changes})
    session.add(call)
    session.flush()
    return call


def _attempt(session, call: LLMCall, **changes) -> LLMAttempt:
    values = {
        "call_id": call.id,
        "attempt_no": 1,
        "model": "m",
        "request": {},
        "outcome": "ok",
        "duration_ms": 1,
    }
    attempt = LLMAttempt(**{**values, **changes})
    session.add(attempt)
    session.flush()
    return attempt


def test_valid_rows(session):
    first = _call(session, outcome="ok")
    _attempt(session, first, outcome="invalid_output")
    attempt = _attempt(session, first, attempt_no=2)
    _call(session, outcome="ok", cached_attempt_id=attempt.id)
    _call(session)  # 未完成
    # 没有响应时是 SQL 的 NULL，不是 JSON 的 null
    assert session.scalar(text("SELECT count(*) FROM llm_attempt WHERE response IS NULL")) == 2


@pytest.mark.parametrize("outcome", ["unknown", "not_configured"])
def test_outcome_values(session, outcome):
    with pytest.raises(IntegrityError, match="ck_llm_call_outcome_enum"):
        _call(session, outcome=outcome)


def test_attempt_outcome_values(session):
    with pytest.raises(IntegrityError, match="ck_llm_attempt_outcome_enum"):
        _attempt(session, _call(session), outcome="unknown")


@pytest.mark.parametrize("outcome", [None, "timeout"])
def test_cached_call_is_ok(session, outcome):
    attempt = _attempt(session, _call(session, outcome="ok"))
    with pytest.raises(IntegrityError, match="ck_llm_call_cached_is_ok"):
        _call(session, cached_attempt_id=attempt.id, outcome=outcome)


def test_attempt_no_starts_from_one(session):
    with pytest.raises(IntegrityError, match="ck_llm_attempt_attempt_no_from_one"):
        _attempt(session, _call(session), attempt_no=0)


def test_attempt_no_is_unique_within_a_call(session):
    call = _call(session)
    _attempt(session, call, outcome="invalid_output")
    with pytest.raises(IntegrityError, match="uq_llm_attempt_call_id_attempt_no"):
        _attempt(session, call)


def test_at_most_one_success_per_call(session):
    call = _call(session)
    _attempt(session, call)
    with pytest.raises(IntegrityError, match="uq_llm_attempt_call_id_ok"):
        _attempt(session, call, attempt_no=2)


def test_referenced_rows_cannot_be_deleted(session):
    call = _call(session, outcome="ok")
    attempt = _attempt(session, call)
    with pytest.raises(IntegrityError, match="fk_llm_attempt_call_id"), session.begin_nested():
        session.delete(call)
        session.flush()
    _call(session, outcome="ok", cached_attempt_id=attempt.id)
    with pytest.raises(IntegrityError, match="fk_llm_call_cached_attempt_id"):
        session.delete(attempt)
        session.flush()
