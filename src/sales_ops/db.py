"""数据库访问：Engine、Session 工厂与 ORM 基类。

模块导入时不连接数据库、不读配置；调用方传入地址创建 Engine，测试可以指向测试库。

会话用法：一次操作一个 Session，事务由 `s.begin()` 包住，正常退出提交、异常回滚：

    with factory() as s, s.begin():
        s.add(...)
"""

from enum import StrEnum

from alembic.config import Config
from sqlalchemy import CheckConstraint, Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from sales_ops.config import PROJECT_ROOT

ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"

# 约束命名约定：所有环境里约束名一致，迁移中才能按名修改或删除约束。
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(column_0_N_label)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def enum_check(column: str, enum: type[StrEnum]) -> CheckConstraint:
    """`CHECK (<列> IN (<枚举全部取值>))`，约束名 `ck_<表>_<列>_enum`。

    列为空时条件结果为 NULL，视为通过：可空列的"没写"不受影响。
    枚举类记在 `info["enum"]` 中，测试据此核对数据库中的取值清单与代码一致。
    """
    values = ", ".join(f"'{member.value}'" for member in enum)
    return CheckConstraint(f"{column} IN ({values})", name=f"{column}_enum", info={"enum": enum})


CONNECT_TIMEOUT_SECONDS = 5
# 等别的事务释放锁的上限：超过就报错（55P03），不无限等待。
LOCK_TIMEOUT_SECONDS = 5


def create_engine_from(url: str) -> Engine:
    # 连接超时：数据库不可达时尽快失败，而不是无限等待。
    return create_engine(
        url,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": f"-c lock_timeout={LOCK_TIMEOUT_SECONDS}s",
        },
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def alembic_config(url: str) -> Config:
    """指向给定数据库的 Alembic 配置，供测试与命令行在代码中运行或查询迁移。"""
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["database_url"] = url
    # 在代码中调用时不让 env.py 重设日志配置（会关闭调用方已有的日志器）。
    cfg.attributes["skip_logging_config"] = True
    return cfg
