# 版本历史

| 版本 | 完成日期 | 内容 | 提案 |
|---|---|---|---|
| V1.1 | 2026-11-26 | 工程骨架：Python 3.11 + uv；PostgreSQL 18（Docker Compose）；SQLAlchemy 2 + Alembic；pydantic-settings 配置；pytest（真实 PostgreSQL、每个测试回滚）；`sales-ops check`；第一张表 `customer` 跑通"模型 → 迁移 → 写入 → 读取 → 测试"。测试 16 项 | `changes/v1.1.md` |
| V1.2 | 2026-12-09 | 业务数据模型：按审定的 ER 图建成 28 张表（主数据与 ISO 代码表、合同层、订单层、生产、出运与交付、收款）；枚举由 `StrEnum` 生成 CHECK；复合外键保证同一份文件内的引用；当前 + 版本 + 变更记录保存历史；状态不存储、由事实算出；`sales-ops seed-demo` 写入完整的虚构项目。分两步实施。测试 218 项 | `changes/v1.2.md` |
| V1.3 | 2026-12-28 | 业务台账 API：服务层（读写的唯一入口，写入前检查规则，只 `flush` 不提交）与 FastAPI 接口；项目全貌、合同与订单详情；主数据与事实的登记、修改（JSON Merge Patch，子记录整体替换）、删除；11 条登记规则；RFC 9457 错误响应，带错误代码与规则编号；`sales-ops serve` 与 API 文档页；模块改名"业务台账"。分两步实施。测试 340 项 | `changes/v1.3.md` |
