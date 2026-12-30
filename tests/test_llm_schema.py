"""输出结构的写法检查：每条约定一个违反的例子，和一个合格的例子。"""

import json
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, RootModel, create_model

from sales_ops.llm.schema import EXHAUSTIVE, SchemaError, output_schema


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Currency(StrEnum):
    USD = "USD"
    EUR = "EUR"


class Loose(BaseModel):
    a: str


class Line(Strict):
    name: str
    minimum: int  # 字段名与关键字相同，不受影响


class Good(Strict):
    payer: str
    received_on: date | None = Field(description="没有写时为 null")
    amount: str = Field(pattern=r"^[0-9]+$")
    currency: Currency | None
    kind: Literal["a", "b", "other"]
    side: Annotated[Literal["in", "out"], Field(json_schema_extra=EXHAUSTIVE)]
    direction: Currency = Field(json_schema_extra=EXHAUSTIVE)
    lines: list[Line]


def _model(annotation: Any, field: Any = ...) -> type[BaseModel]:
    return create_model("Bad", __base__=Strict, x=(annotation, field))


def test_good_schema_is_generated():
    schema = output_schema(Good)
    assert list(schema["properties"]) == schema["required"] == list(Good.model_fields)
    assert schema["additionalProperties"] is False
    assert schema["properties"]["received_on"]["description"] == "没有写时为 null"
    assert "x-exhaustive" not in json.dumps(schema)


@pytest.mark.parametrize(
    ("model", "message"),
    [
        (Loose, "Loose：要禁止多余字段"),
        (_model(Loose), "Loose：要禁止多余字段"),
        (_model(dict[str, str]), "Bad.x：要禁止多余字段"),
        (_model(str | None, None), "Bad.x：不能有默认值"),
        (_model(Decimal), "Bad.x：不能用 Decimal"),
        (_model(float | None), "Bad.x：不能用 Decimal"),
        (_model(list[float]), "Bad.x[]：不能用 Decimal"),
        (_model(int, Field(ge=0)), "Bad.x：minimum"),
        (_model(int, Field(lt=9)), "Bad.x：exclusiveMaximum"),
        (_model(str, Field(max_length=5)), "Bad.x：maxLength"),
        (_model(list[str], Field(min_length=1)), "Bad.x：minItems"),
        (_model(Literal["USD", "EUR"]), "Bad.x：枚举要允许 None"),
        (_model(Literal["USD"]), "Bad.x：枚举要允许 None"),
        (_model(Currency), "Bad.x：枚举要允许 None"),
        (_model(list[Currency]), "Bad.x[]：枚举要允许 None"),
        (RootModel[list[str]], "根必须是对象"),
    ],
)
def test_bad_schema_is_rejected(model, message):
    with pytest.raises(SchemaError) as exc:
        output_schema(model)
    assert message in str(exc.value)
    assert len(str(exc.value).splitlines()) == 1


@pytest.mark.parametrize(
    "annotation", [Literal["USD"] | None, Literal["USD"] | str, Line | None, list[Currency | None]]
)
def test_enum_with_a_way_out_is_accepted(annotation):
    output_schema(_model(annotation))
