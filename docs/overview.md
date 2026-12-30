# 系统概览

最后更新：2026-12-30（V2.1 统一调用与结构化输出）

本文写系统现在能做什么、怎么准备环境与运行、怎么验收。架构与约定见 `design.md`。

## 1. 现在能做什么

- 工程骨架：配置、本机数据库、数据库访问、迁移、测试与命令行检查。
- 业务台账的数据模型：`business-model.mmd` 中的 28 张表（主数据与代码表、合同层、订单层、生产、出运与交付、收款），约束由数据库保证，违反规则的数据写不进去。
- 演示数据：`sales-ops seed-demo` 写入一个虚构项目，从签约、补充合同、下单到生产、出运、交付、收款。
- 收款状态、是否按时交付等状态不存储，用 SQL 由事实算出。
- 业务台账 API（`sales-ops serve`，在 API 文档页操作）：
  - 查询：项目全貌（合同、订单、生产、出运，付款节点附应收、已收、未收），合同与订单详情，主数据、代码表与到账的列表；
  - 登记、修改、删除：项目、客户、产品；生产订单、出运、交付事件、请款、到账；
  - 违反业务规则的写入被拒绝，错误响应给出错误代码与 `business-rules.md` 的规则编号；
  - 修改、删除可以带版本号：记录在那之后被改过就拒绝，并返回最新数据；
  - 两个请求同时到达时，跨记录的规则（到账不超应收、交付环节先后、累计排产不超订单数量）仍然成立；
  - 审计：每次登记、修改、删除都留下记录，可以查一条记录的历史（已删除的也能查）或最近的改动。
- 合同与订单只能查询，写入等导入流程（第 4 阶段）。
- LLM 调用层（供后续模块使用，还没有接业务）：按给定结构返回校验过的结果，失败分种类；相同的请求沿用以前的结果；每次调用留下记录，可按任务统计花费。`sales-ops llm-demo` 演示从虚构的到账通知中提取字段。
- 没有鉴权（只在本机监听）、防重复提交与界面。

## 2. 准备环境

前提：uv；Docker Desktop（已启动）。

| 步骤 | 命令 |
|---|---|
| 启动本机数据库 | `docker compose up -d`（`docker compose ps` 中 `db` 为 healthy） |
| 配置 | 复制 `.env.example` 为 `.env`；要调用 LLM 时填 `OPENROUTER_API_KEY`（建密钥时设每月额度上限） |
| 安装依赖与 Python 3.11 | `uv sync` |
| 建表 | `uv run alembic upgrade head` |
| 检查 | `uv run sales-ops check` |

- 数据库地址的主机写 `127.0.0.1`，不写 `localhost`：本机 `localhost` 先解析为 IPv6 `::1`，连接挂起直到超时。
- 数据库容器的账号与密码只用于本机，写在 `compose.yaml` 与 `.env.example` 中。
- 数据保存在命名数据卷中；`docker compose down -v` 删除数据卷，即清空数据库。

## 3. 常用命令

| 命令 | 作用 |
|---|---|
| `uv run sales-ops check` | 检查配置、数据库连接与迁移版本 |
| `uv run sales-ops seed-demo` | 写入演示项目 `DEMO-01`；已存在时跳过 |
| `uv run sales-ops serve [--port 8000]` | 启动 API，只监听 `127.0.0.1`；API 文档页为 `http://127.0.0.1:8000/docs` |
| `uv run sales-ops llm-demo [--sample no-ref] [--refresh]` | 真实调用一次 LLM（有少量花费）；`no-ref` 为没有流水号的通知；`--refresh` 不用缓存 |
| `uv run sales-ops llm-stats` | 按任务统计 LLM 调用的次数、token、花费与耗时 |
| `uv run alembic upgrade head` / `downgrade base` | 迁移到最新 / 撤销全部迁移 |
| `uv run alembic current` / `history` | 当前迁移版本 / 迁移链 |
| `uv run alembic revision --autogenerate -m "<说明>"` | 由模型与数据库的差异生成迁移草稿（须人工审核） |
| `uv run pytest` | 运行测试（需要数据库容器在运行） |
| `uv run ruff check` / `ruff format` | 代码检查 / 格式化 |
| `docker compose stop db` / `start db` | 停止 / 启动数据库 |
| `docker compose exec db psql -U sales_ops` | 进入数据库命令行 |

`sales-ops` 各命令的退出码（`serve` 为启动前检查）：

| 退出码 | 含义 |
|---|---|
| 0 | 全部正常 |
| 1 | 配置缺失或无效 |
| 2 | 连不上数据库 |
| 3 | 迁移未执行或不是最新（`seed-demo`、`llm-demo`、`llm-stats`：表不存在） |
| 4 | LLM 调用失败，含没有配置密钥 |

## 4. 使用 API

- 启动 `sales-ops serve`，在 `/docs` 页面上展开接口，点 "Try it out"，填参数后执行。每个接口列出可能返回的错误代码与示例。
- 演示项目的内容与各记录的 id 写在 `src/sales_ops/ledger/demo.py` 开头。
- 修改（`PATCH`）：没传的字段不变，传 `null` 清空；传子记录列表时整体替换，要列出全部行，每行写全字段。
- 版本号：每条可修改的记录都带 `version`。修改、删除时填查询参数 `version`，不符返回 409 `version_conflict`，`current` 是最新数据；不填则直接覆盖。
- 原因：登记、修改、删除时可填查询参数 `reason`，写入审计。
- 审计：`GET /audit/operations`，最近的在前；查一条记录的历史时同时填 `table` 与 `id`。改动从 V1.4 起记录，演示数据的写入不记。
- 返回 503 `busy` 表示另一个写入正占用同一条记录，稍后重试。
- API 文档页的样式与脚本从 `cdn.jsdelivr.net` 加载，页面空白时检查网络代理。

## 5. 在代码中读写

直接写库只经过数据库约束，不经过服务层的规则检查；正式的写入走 API 或服务函数。写入前要用 `start_audit` 说明来源，否则报错；每个事务说明一次。在 `uv run python` 中粘贴（数据库已迁移到最新）：

```python
from sqlalchemy import select
from sales_ops.config import Settings
from sales_ops.db import create_engine_from, make_session_factory
from sales_ops.ledger.audit import start_audit
from sales_ops.ledger.models import Customer
from sales_ops.ledger.vocab import AuditPath
factory = make_session_factory(create_engine_from(Settings().database_url.get_secret_value()))
with factory() as s, s.begin():
    start_audit(s, AuditPath.MANUAL, "试写")
    s.add(Customer(name="Acme Instruments GmbH", country="DEU"))

with factory() as s: print([(c.id, c.name, c.created_at) for c in s.scalars(select(Customer))])

```

第一个 `with` 写入并提交；第二个 `with` 用新的 Session 查询并打印。`id` 与 `created_at` 由数据库生成。`country` 是 ISO 3166-1 三位字母代码，不在代码表中时被外键拒绝。

## 6. 验收

- 自动检查：`uv run pytest`、`uv run ruff check`、`uv run ruff format --check` 全部通过。
- 登记规则的验收步骤写成了测试（`tests/test_api_acceptance.py`），在演示项目上依次执行。
- 测试使用单独的测试库（`<库名>_test`，迁移往返测试另用 `<库名>_migrations_test`，并发测试另用 `<库名>_concurrency_test`），不影响开发库；库不存在时自动创建。
