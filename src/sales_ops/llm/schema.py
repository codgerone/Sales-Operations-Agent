"""由 Pydantic 模型生成发给模型的 JSON Schema，并检查写法。

只用各家都支持的部分，换模型时不用重写；更严的规则写成 Pydantic 校验器，在本地执行。
不符合时抛 `SchemaError`：这是程序错误，不发请求。
"""

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

_EXHAUSTIVE_KEY = "x-exhaustive"
# 声明枚举的取值已覆盖所有情况：Field(json_schema_extra=EXHAUSTIVE)。这个标记不发给模型。
EXHAUSTIVE = {_EXHAUSTIVE_KEY: True}

FORBIDDEN_KEYWORDS = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "uniqueItems",
)


class SchemaError(ValueError):
    """输出结构的写法不符合约定。"""


def output_schema(output: type[BaseModel]) -> dict[str, Any]:
    """发给模型的 JSON Schema。"""
    schema = output.model_json_schema()
    problems = list(_problems(schema, output.__name__, schema.get("$defs", {})))
    if schema.get("type") != "object":
        problems.insert(0, f"{output.__name__}：根必须是对象")
    if problems:
        raise SchemaError("\n".join(problems))
    return _without_marker(schema)


def _children(node: dict[str, Any], path: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """直接的下级 Schema。属性名与关键字分开处理：字段可以叫 minimum。"""
    for name, child in node.get("properties", {}).items():
        yield f"{path}.{name}", child
    for name, child in node.get("$defs", {}).items():
        yield name, child
    if isinstance(node.get("items"), dict):
        yield f"{path}[]", node["items"]
    for keyword in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for child in node.get(keyword, []):
            yield path, child


def _problems(
    node: dict[str, Any], path: str, defs: dict[str, Any], check_enum: bool = True
) -> Iterator[str]:
    if node.get("type") == "object":
        if node.get("additionalProperties") is not False:
            yield f'{path}：要禁止多余字段（ConfigDict(extra="forbid")），也不能用 dict'
        optional = set(node.get("properties", {})) - set(node.get("required", []))
        for name in sorted(optional):
            yield f"{path}.{name}：不能有默认值；可能没有的字段写成必填、允许 None"
    if node.get("type") == "number":
        yield f"{path}：不能用 Decimal 或浮点数，用字符串加 pattern"
    for keyword in FORBIDDEN_KEYWORDS:
        if keyword in node:
            yield f"{path}：{keyword} 不是各家都支持，改用 Pydantic 校验器"
    if check_enum and _is_closed_enum(node, defs):
        yield (
            f"{path}：枚举要允许 None 或含 other，否则不在选项里的值会被填成错的；"
            "取值确实覆盖所有情况时加 json_schema_extra=EXHAUSTIVE"
        )
    # 联合类型在整体上检查；$defs 中的枚举在引用它的字段上检查：能不能为 None 由那里决定
    checked_elsewhere = {id(child) for child in node.get("$defs", {}).values()}
    for keyword in ("anyOf", "oneOf", "allOf"):
        checked_elsewhere |= {id(child) for child in node.get(keyword, [])}
    for child_path, child in _children(node, path):
        yield from _problems(child, child_path, defs, id(child) not in checked_elsewhere)


def _is_closed_enum(node: dict[str, Any], defs: dict[str, Any]) -> bool:
    """只能取固定的值，而且没有"没写""其他"这样的出口。"""
    if node.get(_EXHAUSTIVE_KEY):
        return False
    values: list[Any] = []
    for leaf in _leaves(node, defs):
        if "enum" in leaf:
            values += leaf["enum"]
        elif "const" in leaf:
            values.append(leaf["const"])
        elif leaf.get("type") == "null":
            values.append(None)
        else:
            return False
    return None not in values and "other" not in values


def _leaves(node: dict[str, Any], defs: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """展开引用与联合类型。"""
    if "$ref" in node:
        yield from _leaves(defs[node["$ref"].removeprefix("#/$defs/")], defs)
        return
    options = node.get("anyOf") or node.get("oneOf") or node.get("allOf")
    if not options:
        yield node
    for option in options or []:
        yield from _leaves(option, defs)


def _without_marker(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_marker(v) for k, v in value.items() if k != _EXHAUSTIVE_KEY}
    if isinstance(value, list):
        return [_without_marker(v) for v in value]
    return value
