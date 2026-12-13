"""业务台账服务层的输入输出模型（Pydantic）。HTTP 接口与以后的 Agent 工具都用这些模型。

约定（docs/changes/v1.3.md "接口模型"）：
- 字段名、类型与精度与数据库一致；金额、单价、数量用 Decimal，JSON 中输出为字符串。
- 写入模型 `extra="forbid"`：未知字段是错误，不静默忽略。
- 修改模型（XxxUpdate）按 JSON Merge Patch：没传的字段不变，传 null 的清空。
  非空列写成 `字段: 类型 = None`：可以不传，传 null 时校验失败（默认值不参与校验）。
  归属字段不出现在修改模型中（规则 9.3）。
- 输出模型不含 `created_at` 与复合外键的冗余列。
"""

from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, StringConstraints

from sales_ops.ledger.vocab import Awaiting, ProductType

# ISO 三位字母代码（国家 ISO 3166-1，币种 ISO 4217）
Code3 = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
# 必填的文本：去掉首尾空白后不能为空
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class InModel(BaseModel):
    # use_enum_values：枚举存为取值字符串，与数据库的 TEXT + CHECK 一致。
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class OutModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """列表：本页的行与符合条件的总行数。"""

    items: list[T]
    total: int


# ---------- 代码表 ----------


class CountryOut(OutModel):
    code: str
    name_zh: str
    name_en: str


class CurrencyOut(OutModel):
    code: str
    name_zh: str


# ---------- 主数据 ----------


class ProjectCreate(InModel):
    code: Text
    name: Text
    awaiting: Awaiting | None = None


class ProjectUpdate(InModel):
    code: Text = None
    name: Text = None
    awaiting: Awaiting | None = None


class ProjectOut(OutModel):
    id: int
    code: str
    name: str
    awaiting: Awaiting | None


class CustomerCreate(InModel):
    name: Text
    country: Code3
    tax_id: str | None = None


class CustomerUpdate(InModel):
    name: Text = None
    country: Code3 = None
    tax_id: str | None = None


class CustomerOut(OutModel):
    id: int
    name: str
    country: str
    tax_id: str | None


class ProductCreate(InModel):
    model: Text
    name: Text
    product_type: ProductType


class ProductUpdate(InModel):
    model: Text = None
    name: Text = None
    product_type: ProductType = None


class ProductOut(OutModel):
    id: int
    model: str
    name: str
    product_type: ProductType
