"""错误响应：RFC 9457（application/problem+json），扩展字段 `code`，按需 `rule`、`errors`、`constraint`、
`current`。

- `title` 为状态码的标准短语（RFC 9110）；`type` 省略（即 about:blank）。
- 不返回 SQL 与数据库的原始报错；意料之外的错误只写日志。
- API 文档：各路由用 `problem_responses(...)` 声明可能返回的错误代码，`document_problem_responses`
  把文档中错误响应的媒体类型改为 application/problem+json，与实际一致。
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from sales_ops.ledger.errors import (
    BUSY_MESSAGES,
    RULES,
    Busy,
    ConstraintError,
    ConstraintViolation,
    Duplicate,
    LedgerError,
    NotFound,
    ReferenceNotFound,
    RuleViolation,
    StillReferenced,
    VersionConflict,
    from_integrity_error,
    from_operational_error,
)

logger = logging.getLogger("sales_ops.api")

PROBLEM_JSON = "application/problem+json"

STATUS = {
    NotFound: 404,
    ReferenceNotFound: 422,
    RuleViolation: 422,
    Duplicate: 409,
    StillReferenced: 409,
    VersionConflict: 409,
    ConstraintViolation: 422,
    Busy: 503,
}

RETRY_AFTER_SECONDS = 1  # 503 busy 的 Retry-After


# Python 3.11 的 HTTPStatus 仍用旧短语；RFC 9110 改名为 Unprocessable Content。
TITLES = {422: "Unprocessable Content"}


# ---------- 文档：错误响应的格式与各错误代码 ----------


class FieldError(BaseModel):
    loc: list[str | int] = Field(description='出错的位置，如 ["body", "country"]')
    msg: str
    type: str


class Problem(BaseModel):
    """错误响应（RFC 9457）。程序按 `code` 判断，`detail` 给人看。"""

    title: str = Field(description="状态码的标准短语")
    status: int
    detail: str = Field(description="错在哪里")
    code: str = Field(description="错误代码，见各接口 Responses 中的说明")
    rule: str | None = Field(None, description="违反业务规则时：business-rules.md 中的规则编号")
    errors: list[FieldError] | None = Field(None, description="格式不对或引用不存在时：哪些字段")
    constraint: str | None = Field(None, description="被数据库约束拦下时：约束名")
    current: dict[str, Any] | None = Field(None, description="版本冲突时：当前的完整记录")


def _rule(code: str, description: str, detail: str) -> tuple[int, str, dict[str, Any]]:
    rule = RULES[code]
    return 422, f"{description}（规则 {rule}）", {"detail": detail, "rule": rule}


# 错误代码 → (状态码, 说明, 示例响应中特有的字段)
ERROR_CODES: dict[str, tuple[int, str, dict[str, Any]]] = {
    "validation_error": (
        422,
        "请求格式不对：缺字段、多字段、类型或取值不对；`errors` 指出字段",
        {
            "detail": "请求格式不对：body.id",
            "errors": [
                {
                    "loc": ["body", "id"],
                    "msg": "Extra inputs are not permitted",
                    "type": "extra_forbidden",
                }
            ],
        },
    ),
    "reference_not_found": (
        422,
        "引用的记录不存在；`errors` 指出字段",
        {
            "detail": "country：国家 XXX 不存在",
            "errors": [
                {
                    "loc": ["body", "country"],
                    "msg": "country：国家 XXX 不存在",
                    "type": "reference_not_found",
                }
            ],
        },
    ),
    "constraint_violation": (
        422,
        "被数据库约束拦下（上层校验漏掉的情况）；`constraint` 为约束名",
        {"detail": "违反数据库约束", "constraint": "ck_product_product_type_enum"},
    ),
    "not_found": (404, "路径中的记录不存在", {"detail": "客户 42 不存在"}),
    "duplicate": (
        409,
        "与已有记录重复（如编号已存在）；`constraint` 为约束名",
        {"detail": "项目编号已存在", "constraint": "uq_project_code"},
    ),
    "still_referenced": (
        409,
        "仍被别的记录引用，不能删除；`constraint` 为约束名",
        {"detail": "仍被合同引用，不能删除", "constraint": "fk_contract_customer_id_customer"},
    ),
    "version_conflict": (
        409,
        "填了 `version`，而记录在那之后被改过（规则 9.4）；`current` 为当前的完整记录，看过之后重新提交",
        {
            "detail": "客户 1 已被改过：你依据的是第 1 版，现在是第 2 版",
            "rule": RULES["version_conflict"],
            "current": {
                "id": 1,
                "version": 2,
                "name": "Acme Instruments GmbH",
                "country": "DEU",
                "tax_id": None,
            },
        },
    ),
    "busy": (
        503,
        "记录正被另一个操作占用，等待超时；没有写入任何改动，稍后重试（`Retry-After`）",
        {"detail": BUSY_MESSAGES["55P03"]},
    ),
    # ---------- 违反业务规则：`rule` 为规则编号（ledger/errors.py 的 RULES） ----------
    "children_required": _rule("children_required", "子记录至少要有一条", "到账的分配至少要有一条"),
    "ownership_immutable": _rule(
        "ownership_immutable",
        "归属登记后不能修改；挂错了删除后重新登记",
        "customer_id 登记后不能修改；挂错了请删除后重新登记",
    ),
    "actual_date_in_future": _rule(
        "actual_date_in_future",
        "登记为实际的日期晚于今天",
        "到账日 2026-12-31 晚于今天 2026-12-28",
    ),
    "receipt_customer_mismatch": _rule(
        "receipt_customer_mismatch",
        "到账分给了别的客户的付款节点",
        "付款节点 4 属于客户 1，到账来自客户 2",
    ),
    "receipt_currency_mismatch": _rule(
        "receipt_currency_mismatch",
        "到账币种与付款节点所在订单的币种不同",
        "付款节点 4 的订单币种为 USD，到账币种为 EUR",
    ),
    "receipt_not_fully_allocated": _rule(
        "receipt_not_fully_allocated",
        "分配之和不等于到账金额",
        "到账金额 5000.00，分配之和 4000.00，两者必须相等",
    ),
    "node_over_received": _rule(
        "node_over_received",
        "付款节点累计分到的金额超过应收金额",
        "付款节点 4 应收 9600.00，其他到账已分 5000.00，这笔再分 5000.00 就超过应收",
    ),
    "cross_project_batch": _rule(
        "cross_project_batch",
        "出运或生产订单含有别的项目的批次",
        "订单批次 3 属于项目 2，不是 1",
    ),
    "production_product_mismatch": _rule(
        "production_product_mismatch",
        "生产明细的产品与分配指向的订单明细的产品不同",
        "第 1 行生产明细的产品为 1，订单批次明细 2 的产品为 2",
    ),
    "production_allocation_mismatch": _rule(
        "production_allocation_mismatch",
        "一行生产明细的分配之和不等于这一行的数量",
        "第 1 行生产明细的数量为 100.000，分配之和 90.000，两者必须相等",
    ),
    "batch_line_over_produced": _rule(
        "batch_line_over_produced",
        "订单批次明细在各生产订单中累计分配的数量超过该行的数量",
        "订单批次明细 24 的数量为 600.000，其他生产订单已分配 500.000，"
        "这张再分配 200.000 就超过该行的数量",
    ),
    "delivery_date_not_d_group": _rule(
        "delivery_date_not_d_group",
        "非 D 组术语（DAP、DPU、DDP）的批次填了预计或实际送达日",
        "订单批次 3 的贸易术语为 FOB，只有 D 组（DAP、DPU、DDP）才填写送达日",
    ),
    "customs_date_not_ddp": _rule(
        "customs_date_not_ddp",
        "出运中没有 DDP 批次，却填了清关日",
        "出运中没有 DDP 的批次，不填写清关日",
    ),
    "delivery_steps_out_of_order": _rule(
        "delivery_steps_out_of_order",
        "一批货的交付环节日期先后颠倒：交出、到港、清关、送达、安装完成、上线投运、验收",
        "订单批次 1 的验收日 2026-06-01 早于安装完成日 2026-06-20",
    ),
}


def _example(code: str) -> dict[str, Any]:
    status, _, fields = ERROR_CODES[code]
    title = TITLES.get(status) or HTTPStatus(status).phrase
    return {"title": title, "status": status, "detail": fields["detail"], "code": code, **fields}


def problem_responses(*codes: str) -> dict[int | str, dict[str, Any]]:
    """路由的 `responses` 参数：按状态码列出这个接口可能返回的错误代码，每个代码一个示例。"""
    by_status: dict[int, list[str]] = {}
    for code in codes:
        by_status.setdefault(ERROR_CODES[code][0], []).append(code)
    return {
        status: {
            "model": Problem,
            "description": "\n".join(f"- `{c}`：{ERROR_CODES[c][1]}" for c in group),
            "content": {
                "application/json": {"examples": {c: {"value": _example(c)} for c in group}}
            },
        }
        for status, group in sorted(by_status.items())
    }


def document_problem_responses(app: FastAPI) -> None:
    """文档中的错误响应：媒体类型改为 application/problem+json（FastAPI 默认写 application/json）。"""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = generate()
            for operations in schema["paths"].values():
                for operation in operations.values():
                    for status, response in operation.get("responses", {}).items():
                        content = response.get("content", {})
                        if status[0] in "45" and "application/json" in content:
                            response["content"] = {PROBLEM_JSON: content["application/json"]}
        return app.openapi_schema

    app.openapi = openapi


# ---------- 响应 ----------


def problem(status: int, code: str, detail: str, **extensions: Any) -> JSONResponse:
    title = TITLES.get(status) or HTTPStatus(status).phrase
    body = {"title": title, "status": status, "detail": detail, "code": code}
    body.update({k: v for k, v in extensions.items() if v is not None})
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON)


def ledger_error_response(exc: LedgerError) -> JSONResponse:
    status = STATUS.get(type(exc), 422)
    if isinstance(exc, RuleViolation):
        return problem(status, exc.code, exc.detail, rule=exc.rule)
    if isinstance(exc, Busy):
        response = problem(status, exc.code, exc.detail)
        response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
        return response
    if isinstance(exc, VersionConflict):
        current = exc.current.model_dump(mode="json")
        return problem(status, exc.code, exc.detail, rule=exc.rule, current=current)
    if isinstance(exc, ConstraintError):
        return problem(status, exc.code, exc.detail, constraint=exc.constraint)
    if isinstance(exc, ReferenceNotFound):
        error = {"loc": ["body", *exc.field], "msg": exc.detail, "type": exc.code}
        return problem(status, exc.code, exc.detail, errors=[error])
    return problem(status, exc.code, exc.detail)


def _ledger_error(request: Request, exc: LedgerError) -> JSONResponse:
    return ledger_error_response(exc)


def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    fields = "、".join(".".join(map(str, e["loc"])) for e in errors)
    return problem(422, "validation_error", f"请求格式不对：{fields}", errors=errors)


def _integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
    """兜底：服务层没有转换的数据库约束错误。出现说明上层校验漏了一种情况。"""
    error = from_integrity_error(exc, deleting=request.method == "DELETE")
    logger.warning("数据库约束拦下了请求 %s %s：%s", request.method, request.url.path, error.code)
    return ledger_error_response(error)


def _operational_error(request: Request, exc: OperationalError) -> JSONResponse:
    """兜底：服务层没有转换的等锁超时与死锁。其余（如连接断开）原样抛出，按 500 处理。"""
    error = from_operational_error(exc)
    if error is None:
        raise exc
    logger.warning("请求 %s %s：%s", request.method, request.url.path, error.detail)
    return ledger_error_response(error)


def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """框架自己的错误：路径不存在、方法不允许。"""
    codes = {404: "not_found", 405: "method_not_allowed"}
    response = problem(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))
    response.headers.update(exc.headers or {})
    return response


def _internal_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("未处理的错误：%s %s", request.method, request.url.path)
    return problem(500, "internal_error", "服务器内部错误，详细信息见服务器日志")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(LedgerError, _ledger_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(IntegrityError, _integrity_error)
    app.add_exception_handler(OperationalError, _operational_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _internal_error)
