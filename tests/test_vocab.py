from sales_ops.db import enum_check
from sales_ops.ledger.vocab import AmountMethod, Incoterm


def test_enum_check_lists_every_value():
    ck = enum_check("amount_method", AmountMethod)
    assert ck.name == "amount_method_enum"
    assert str(ck.sqltext) == "amount_method IN ('percent', 'fixed', 'balance')"
    assert ck.info["enum"] is AmountMethod


def test_incoterms_2020_has_eleven_terms():
    assert len(Incoterm) == 11
