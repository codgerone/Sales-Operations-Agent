"""测试用的假提供方：按剧本返回，不联网。

请求体与响应的解读沿用 OpenRouter 的实现，只替换"发出请求"这一步。
"""

import copy
import json
from typing import Any

from pydantic import SecretStr

from sales_ops.llm.errors import ErrorKind
from sales_ops.llm.provider import OpenRouterProvider, Reply


def completion(content: Any, *, finish_reason: str = "stop", cost: float = 0.001) -> dict[str, Any]:
    """一份 OpenRouter 格式的响应；content 不是字符串时转成 JSON。"""
    if content is not None and not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {
        "id": "gen-1",
        "model": "test/model-0101",
        "provider": "TestHost",
        "choices": [
            {
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content, "refusal": None},
            }
        ],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "prompt_tokens_details": {"cached_tokens": 10},
            "completion_tokens_details": {"reasoning_tokens": 25},
            "cost": cost,
        },
    }


class FakeProvider(OpenRouterProvider):
    """剧本中的每一项对应一次请求：dict 是收到的响应，ErrorKind 是没收到响应的失败，异常则抛出。"""

    def __init__(self, *script: Any, configured: bool = True, data_collection: str = "deny"):
        super().__init__(SecretStr("test-key") if configured else None, data_collection)
        self.script = list(script)
        self.sent: list[dict[str, Any]] = []

    def send(self, payload: dict[str, Any]) -> Reply:
        self.sent.append(copy.deepcopy(payload))
        assert self.script, "发出的请求比剧本多"
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, ErrorKind):
            return Reply(error=step, error_detail="剧本中的失败")
        return self.read(step)
