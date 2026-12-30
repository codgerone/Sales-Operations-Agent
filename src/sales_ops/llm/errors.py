"""LLM 调用的失败：调用方按 `kind` 区分，不解析消息文字。"""

from enum import StrEnum


class ErrorKind(StrEnum):
    NOT_CONFIGURED = "not_configured"  # 没有密钥，没有发出请求
    AUTH_FAILED = "auth_failed"  # 密钥无效
    INSUFFICIENT_CREDIT = "insufficient_credit"  # 余额不足
    FORBIDDEN = "forbidden"  # 密钥的额度上限、地区限制、内容审核
    INVALID_REQUEST = "invalid_request"  # 请求本身有误，要改代码或配置
    TIMEOUT = "timeout"  # 超时，或连接失败
    RATE_LIMITED = "rate_limited"
    PROVIDER_ERROR = "provider_error"  # 服务方故障
    TRUNCATED = "truncated"  # 达到长度上限，内容不完整
    REFUSED = "refused"  # 模型拒绝，或内容过滤
    EMPTY_OUTPUT = "empty_output"  # 正常停止但没有内容
    INVALID_OUTPUT = "invalid_output"  # 不是 JSON，或不符合结构


# 调用记录中的结果：ok = 通过全部检查（含本地校验），否则为失败的种类。
# 没有配置时不发请求、不留记录，所以不含 not_configured。
Outcome = StrEnum(
    "Outcome",
    {"OK": "ok", **{k.name: k.value for k in ErrorKind if k is not ErrorKind.NOT_CONFIGURED}},
)


LABELS = {
    ErrorKind.NOT_CONFIGURED: "没有配置 LLM 密钥",
    ErrorKind.AUTH_FAILED: "密钥无效",
    ErrorKind.INSUFFICIENT_CREDIT: "余额不足",
    ErrorKind.FORBIDDEN: "被服务方禁止（额度上限、地区限制或内容审核）",
    ErrorKind.INVALID_REQUEST: "请求有误",
    ErrorKind.TIMEOUT: "超时或连接失败",
    ErrorKind.RATE_LIMITED: "请求过于频繁",
    ErrorKind.PROVIDER_ERROR: "服务方故障",
    ErrorKind.TRUNCATED: "输出达到长度上限，被截断",
    ErrorKind.REFUSED: "模型拒绝回答，或内容被过滤",
    ErrorKind.EMPTY_OUTPUT: "模型没有返回内容",
    ErrorKind.INVALID_OUTPUT: "输出不符合要求的结构",
}


class LLMError(Exception):
    """这次调用没有拿到能用的结果。`call_id` 指向 llm_call 中的记录，没有发出请求时为空。"""

    def __init__(self, kind: ErrorKind, detail: str | None = None, call_id: int | None = None):
        self.kind = kind
        self.detail = detail
        self.call_id = call_id
        super().__init__(f"{LABELS[kind]}：{detail}" if detail else LABELS[kind])
