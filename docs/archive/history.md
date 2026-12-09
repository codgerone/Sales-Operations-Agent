# 版本历史

| 版本 | 完成日期 | 内容 | 提案 |
|---|---|---|---|
| V1.1 | 2026-11-26 | 工程骨架：Python 3.11 + uv；PostgreSQL 18（Docker Compose）；SQLAlchemy 2 + Alembic；pydantic-settings 配置；pytest（真实 PostgreSQL、每个测试回滚）；`sales-ops check`；第一张表 `customer` 跑通"模型 → 迁移 → 写入 → 读取 → 测试"。测试 16 项 | `changes/v1.1.md` |
| V1.2 | 2026-12-09 | 业务数据模型：按审定的 ER 图建成 28 张表（主数据与 ISO 代码表、合同层、订单层、生产、出运与交付、收款）；枚举由 `StrEnum` 生成 CHECK；复合外键保证同一份文件内的引用；当前 + 版本 + 变更记录保存历史；状态不存储、由事实算出；`sales-ops seed-demo` 写入完整的虚构项目。分两步实施。测试 218 项 | `changes/v1.2.md` |
