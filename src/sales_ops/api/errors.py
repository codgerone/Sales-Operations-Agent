"""错误响应：RFC 9457（application/problem+json），扩展字段 `code`，按需 `rule`、`errors`、`constraint`。

- `title` 为状态码的标准短语（RFC 9110）；`type` 省略（即 about:blank）。
- 不返回 SQL 与数据库的原始报错；意料之外的错误只写日志。
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from sales_ops.ledger.errors import (
    ConstraintError,
    ConstraintViolation,
    Duplicate,
    LedgerError,
    NotFound,
    ReferenceNotFound,
    RuleViolation,
    StillReferenced,
    from_integrity_error,
)

logger = logging.getLogger("sales_ops.api")

PROBLEM_JSON = "application/problem+json"

STATUS = {
    NotFound: 404,
    ReferenceNotFound: 422,
    RuleViolation: 422,
    Duplicate: 409,
    StillReferenced: 409,
    ConstraintViolation: 422,
}


# Python 3.11 的 HTTPStatus 仍用旧短语；RFC 9110 改名为 Unprocessable Content。
TITLES = {422: "Unprocessable Content"}


def problem(status: int, code: str, detail: str, **extensions: Any) -> JSONResponse:
    title = TITLES.get(status) or HTTPStatus(status).phrase
    body = {"title": title, "status": status, "detail": detail, "code": code}
    body.update({k: v for k, v in extensions.items() if v is not None})
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON)


def ledger_error_response(exc: LedgerError) -> JSONResponse:
    status = STATUS.get(type(exc), 422)
    if isinstance(exc, RuleViolation):
        return problem(status, exc.code, exc.detail, rule=exc.rule)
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
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _internal_error)
