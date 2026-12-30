"""配置：从环境变量与项目根目录的 .env 读取，环境变量优先。"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

TEST_DATABASE_URL_ENV = "TEST_DATABASE_URL"
TEST_DATABASE_SUFFIX = "_test"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: SecretStr
    # 业务时区：决定"今天"是哪一天（规则 9.1）。服务器常用 UTC，北京时间早上 8 点前的 UTC 日期还是前一天。
    business_timezone: str = "Asia/Shanghai"

    # LLM：没有密钥时业务台账照常使用，只是不能调用 LLM。
    openrouter_api_key: SecretStr | None = None
    llm_model: str = Field("google/gemini-3.8-flash", min_length=1)
    # deny：不把内容发给可能保存数据的服务方
    llm_data_collection: Literal["deny", "allow"] = "deny"

    @field_validator("business_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"未知的时区：{value}") from exc
        return value

    @field_validator("openrouter_api_key")
    @classmethod
    def _blank_key_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        key = value.get_secret_value().strip() if value else ""
        return SecretStr(key) if key else None

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.business_timezone)


def mask_url(url: str) -> str:
    """数据库地址的可显示形式：密码替换为 ***。"""
    return make_url(url).render_as_string(hide_password=True)


def resolve_test_database_url(settings: Settings, environ: Mapping[str, str] = os.environ) -> str:
    """测试库地址：TEST_DATABASE_URL；未设置时把 database_url 的库名改为 <库名>_test。"""
    explicit = environ.get(TEST_DATABASE_URL_ENV)
    if explicit:
        return explicit
    url = make_url(settings.database_url.get_secret_value())
    return url.set(database=f"{url.database}{TEST_DATABASE_SUFFIX}").render_as_string(
        hide_password=False
    )
