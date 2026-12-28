# 系统设计

最后更新：2026-12-28（V1.3 业务台账 API）

本文写架构、数据模型、各模块职责与关键机制。只写已实现的部分；字段与接口细节以代码和测试为准。

## 1. 技术栈

| 环节 | 选择 | 决策 |
|---|---|---|
| 语言 | Python 3.11（`.python-version`；`requires-python >= 3.11`） | `decisions/001` |
| 依赖管理 | uv；`uv.lock` 进仓库 | `decisions/001` |
| 数据库 | PostgreSQL 18；本机由 Docker Compose 运行 | `decisions/001` |
| 数据库访问 | SQLAlchemy 2.x ORM（同步），驱动 psycopg 3 | `decisions/001` |
| 迁移 | Alembic | `decisions/001` |
| API | FastAPI（同步路由）、Uvicorn；输入输出模型用 Pydantic | `decisions/003` |
| 配置 | pydantic-settings | — |
| 测试与检查 | pytest；Ruff（检查规则：默认 + `I`、`UP`、`B`；格式化） | — |

## 2. 目录与模块

- src 布局：代码在 `src/sales_ops/`，以可编辑方式安装进 `.venv`；测试只能通过已安装的包导入代码。
- 模块化单体：每个后台能力模块是 `sales_ops` 下的一个子包（`vision.md` 第 4 节）。已有：`ledger`（业务台账）。
- 横向基础设施在包的顶层：`config.py`（配置）、`db.py`（数据库访问）、`cli.py`（命令行）。

| 文件 | 职责 |
|---|---|
| `config.py` | `Settings`；数据库地址的密码遮蔽；测试库地址推导 |
| `db.py` | Engine 与 Session 工厂；ORM 基类与约束命名约定；指向给定库的 Alembic 配置 |
| `ledger/vocab.py` | 业务枚举（`StrEnum`）与由枚举生成的 CHECK 约束 |
| `ledger/models.py` | 业务台账的数据库模型（28 张表） |
| `ledger/schemas.py` | 服务层的输入输出模型 |
| `ledger/errors.py` | 业务异常；数据库约束错误的转换；规则的错误代码与编号（`RULES`） |
| `ledger/queries.py` | 只读查询：列表、详情、项目全貌 |
| `ledger/services.py` | 写入与规则检查 |
| `ledger/demo.py` | 演示项目的种子数据；开头写明项目内容 |
| `api/app.py`、`api/deps.py` | 应用工厂；会话、"今天"与分页的依赖 |
| `api/errors.py` | 业务异常 → 错误响应；API 文档中的错误说明（`ERROR_CODES`） |
| `api/routes/` | 按资源分文件的路由 |
| `cli.py` | 入口命令 `sales-ops` |
| `migrations/` | Alembic 运行环境与迁移文件 |

## 3. 配置

- 来源：环境变量与项目根目录的 `.env`，环境变量优先。`.env` 不进 git，`.env.example` 列出全部配置项。
- 必填项缺失或无效时，构造 `Settings` 即失败。
- 密钥类配置用 `SecretStr`，字符串形式与 `repr` 不含明文；对外显示数据库地址时密码替换为 `***`。
- `BUSINESS_TIMEZONE`：业务时区，默认 `Asia/Shanghai`，决定"今天"是哪一天（规则 9.1）。
- 测试库地址：环境变量 `TEST_DATABASE_URL`；未设置时为 `DATABASE_URL` 的库名加后缀 `_test`。

## 4. 数据库访问

- 模块导入时不连接数据库、不读配置；调用方传入地址创建 Engine（`create_engine_from`），再创建 Session 工厂（`make_session_factory`）。
- Engine：连接前检测（`pool_pre_ping`）；连接超时 5 秒。
- 会话：一次操作一个 Session。API 的事务见第 7 节；其余场合事务由 `with factory() as s, s.begin():` 包住，正常退出提交、异常回滚。提交后对象属性不过期（`expire_on_commit=False`），Session 关闭后仍可读取已加载的值。
- 约束命名约定（`Base.metadata`）：主键 `pk_<表>`；外键 `fk_<表>_<列>_<被引用表>`；唯一 `uq_<表>_<列…>`；检查 `ck_<表>_<名>`；索引 `ix_<列…>`。

## 5. 数据模型

实体、关系与字段见 `business-model.mmd`（ER 图，查看页 `business-model.html`）；业务规则见 `business-rules.md`；枚举取值的含义见 `rules/business-vocabulary.md`。本节只写物理实现的通用约定。

- 分层：主数据与代码表；合同层（合同的当前整合版本）；订单层（执行标准，必须填全）；事实（生产、出运与交付、收款）。状态不存储，由约定与事实查询得出。
- 表名、字段名 = ER 图实体名、属性名的小写形式。ER 图之外只多出 `created_at`（每张表）与复合外键用的冗余列（`contract_delivery_line.contract_id`、`order_delivery_line.order_id`）。
- 主键：代码表 `country`、`currency` 用 ISO 三位字母代码；其余表用 `id` BIGINT IDENTITY（ALWAYS）。代码表数据由迁移写入（`migrations/data/`）。
- 类型：金额 `NUMERIC(18,2)`；单价 `NUMERIC(18,6)`；数量 `NUMERIC(18,3)`；百分比 `NUMERIC(7,4)`（`30.0000` = 30%）；业务日期 `DATE`；记录时刻 `TIMESTAMPTZ`；变更的改前、改后 `JSONB`。
- 枚举：列为 `TEXT`，加由 `vocab.py` 中的枚举生成的 `CHECK (列 IN (…))`，约束名 `ck_<表>_<列>_enum`。
- 可空 = 文件没写或尚未发生，不填默认值。订单层的数量、单价、金额非空；事实发生的日期非空。
- 同一份文件内的引用：被引用的行必须属于同一份合同（订单），用复合外键 `(合同或订单 id, 列) → 目标表(合同或订单 id, id)` 保证，目标表有 `UNIQUE (合同或订单 id, id)`。跨层引用（订单行指向合同行）不做复合外键。
- 删除规则：

  | 外键 | 规则 |
  |---|---|
  | 归属的子表（ER 图实线），含事实内部的归属 | `CASCADE` |
  | 主数据；跨层引用；事实指向订单层 | `RESTRICT`：仍被引用时拒绝删除 |
  | 同一份合同（订单）内部的引用 | `NO ACTION`：同样拒绝，但在语句结束时检查，删整份文件时级联的先后顺序不影响结果 |

- 外键列都是某个索引的首列。
- 互相引用成环的外键（批次与付款条款、批次与付款节点）：模型中 `use_alter=True`，迁移中两张表建好后再加。
- 约束名不超过 PostgreSQL 的 63 个字符；按约定生成的名字超长时显式命名。

## 6. 迁移

- 数据库结构只通过 Alembic 迁移改变，不用 `create_all`。
- 数据库地址：调用方放入 `config.attributes["database_url"]` 时用它（测试与命令行），否则取 `Settings().database_url`。`alembic.ini` 不写地址，且只含 ASCII 字符（Alembic 按系统区域编码读取它）。
- 自动生成开启类型比较；生成后经 Ruff 修正导入顺序并格式化。自动生成的迁移是草稿，须人工审核（改名、CHECK 约束、数据迁移不能自动识别）。
- 文件名：`<日期>_<编号>_<说明>.py`（日期为 UTC）。
- 已提交的迁移不再修改；改模型与对应迁移在同一个提交中；每个迁移写 `downgrade`。

## 7. 服务层与 API

- **分层**：接口层（`api/`）→ 服务层（`ledger/`）→ SQLAlchemy，不加 Repository。服务层不依赖 FastAPI，不抛 HTTP 异常；台账的写入都经过服务函数。
- **事务**：一个请求一个 Session、一个事务。服务函数只 `flush`；路由在服务函数返回后提交，提交成功才返回响应；没提交的改动在关闭 Session 时回滚。
- **写入**：事实按聚合写入，子记录随根一起提交。顺序为检查 → 写根 → 写子记录 → 从数据库重新读出返回。
- **规则检查**：在写入前进行，对象是写入后的完整状态（新建时为输入，修改时为现有记录合并输入），新建与修改共用一个检查函数。违反多条时返回第一条：先查请求自身，再查引用是否存在，最后查与其他记录的关系。
- **修改语义**：JSON Merge Patch（RFC 7396）。没传的字段不变；`null` 清空，非空字段传 `null` 被拒绝。子记录列表整体替换：按匹配键对上的行原地更新（id 不变），新的插入，没出现的删除。匹配键：到账分配为付款节点，出运批次为订单批次，生产明细为 `id`，生产分配为批次明细。
- **归属**：归属字段不在修改模型中，请求里出现即拒绝（规则 9.3）。
- **查询**：详情按层批量查询，查询次数固定，不随行数增长。
- **输入输出**：字段名、类型与精度同数据库；`Decimal` 输出为字符串；未知字段被拒绝；不输出 `created_at` 与复合外键的冗余列。
- **时间**：接口层按业务时区取"今天"，作为参数传给服务函数；服务函数不读时钟。
- **错误响应**：RFC 9457（`application/problem+json`），扩展字段 `code`，按需 `rule`、`errors`、`constraint`。不返回 SQL 与数据库的原始报错。
  - 服务层抛业务异常，接口层按异常类型定状态码：不存在 404；重复、仍被引用 409；引用不存在、违反规则、违反约束 422。
  - 数据库约束错误在服务层 `flush` 时按 SQLSTATE 转换；接口层保留同样的转换作为兜底。
- **已知限制**：先查后写，并发请求可能同时通过检查；没有防重复提交；没有鉴权。

## 8. 命令行

- `sales-ops check` 依次检查配置、数据库连接与服务器版本、迁移版本（数据库当前版本与迁移链最新版本是否一致），在第一个失败处停止。退出码见 `overview.md` 第 3 节。
- `sales-ops seed-demo` 在一个事务中写入演示项目 `DEMO-01`，打印各表行数；项目已存在时不写入。表不存在时提示先执行迁移。
- `sales-ops serve` 先做与 `check` 相同的检查，通过后用 Uvicorn 启动 API，只监听 `127.0.0.1`。

## 9. 测试

- 测试连接真实的 PostgreSQL，不用 SQLite 或模拟对象代替。
- 测试库守卫：库名不以 `_test` 结尾时整轮测试终止。
- 数据库连不上或缺少配置时，整轮测试以说明原因的消息终止，不跳过。
- 会话级：测试库不存在时创建，并迁移到最新。
- 函数级 `session`：每个测试在一个外层事务中运行，Session 以保存点方式加入（被测代码的 `commit` 只释放保存点），测试结束时外层事务回滚。
- 迁移测试：在每次重建的空库 `<库名>_migrations_test` 上执行 `upgrade head → downgrade base → upgrade head`；在测试库上比较模型与最新迁移，要求无差异；数据库中的 CHECK 约束与模型逐名一致，枚举 CHECK 的取值与 `vocab.py` 一致；外键列都有索引；约束与索引名不超过 63 个字符。
- 约束测试：每条约束一个用例，在合法数据（`tests/builders.py`）上只改一处，断言错误中出现那条约束的名字。删除规则另有测试。
- 服务层测试直接调用服务函数，每条登记规则有拒绝用例与边界上通过的用例；API 测试用 `TestClient`，会话换成测试会话，"今天"固定。
- 文档测试：`RULES` 中每个错误代码都有说明，且至少被一个接口列出。
- ER 一致性测试：解析 `business-model.mmd`，核对表、列、类型与主键、外键、唯一标记。
