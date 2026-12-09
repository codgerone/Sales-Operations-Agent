# 系统设计

最后更新：2026-12-09（V1.2 业务数据模型）

本文写架构、数据模型、各模块职责与关键机制。只写已实现的部分；字段与接口细节以代码和测试为准。

## 1. 技术栈

| 环节 | 选择 | 决策 |
|---|---|---|
| 语言 | Python 3.11（`.python-version`；`requires-python >= 3.11`） | `decisions/001` |
| 依赖管理 | uv；`uv.lock` 进仓库 | `decisions/001` |
| 数据库 | PostgreSQL 18；本机由 Docker Compose 运行 | `decisions/001` |
| 数据库访问 | SQLAlchemy 2.x ORM（同步），驱动 psycopg 3 | `decisions/001` |
| 迁移 | Alembic | `decisions/001` |
| 配置 | pydantic-settings | — |
| 测试与检查 | pytest；Ruff（检查规则：默认 + `I`、`UP`、`B`；格式化） | — |

## 2. 目录与模块

- src 布局：代码在 `src/sales_ops/`，以可编辑方式安装进 `.venv`；测试只能通过已安装的包导入代码。
- 模块化单体：每个后台能力模块是 `sales_ops` 下的一个子包（`vision.md` 第 4 节）。已有：`business`（业务数据）。
- 横向基础设施在包的顶层：`config.py`（配置）、`db.py`（数据库访问）、`cli.py`（命令行）。

| 文件 | 职责 |
|---|---|
| `config.py` | `Settings`；数据库地址的密码遮蔽；测试库地址推导 |
| `db.py` | Engine 与 Session 工厂；ORM 基类与约束命名约定；指向给定库的 Alembic 配置 |
| `business/vocab.py` | 业务枚举（`StrEnum`）与由枚举生成的 CHECK 约束 |
| `business/models.py` | 业务数据的数据库模型（28 张表） |
| `business/demo.py` | 演示项目的种子数据 |
| `cli.py` | 入口命令 `sales-ops` |
| `migrations/` | Alembic 运行环境与迁移文件 |

## 3. 配置

- 来源：环境变量与项目根目录的 `.env`，环境变量优先。`.env` 不进 git，`.env.example` 列出全部配置项。
- 必填项缺失或无效时，构造 `Settings` 即失败。
- 密钥类配置用 `SecretStr`，字符串形式与 `repr` 不含明文；对外显示数据库地址时密码替换为 `***`。
- 测试库地址：环境变量 `TEST_DATABASE_URL`；未设置时为 `DATABASE_URL` 的库名加后缀 `_test`。

## 4. 数据库访问

- 模块导入时不连接数据库、不读配置；调用方传入地址创建 Engine（`create_engine_from`），再创建 Session 工厂（`make_session_factory`）。
- Engine：连接前检测（`pool_pre_ping`）；连接超时 5 秒。
- 会话：一次操作一个 Session，事务由 `with factory() as s, s.begin():` 包住，正常退出提交、异常回滚。提交后对象属性不过期（`expire_on_commit=False`），Session 关闭后仍可读取已加载的值。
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

## 7. 命令行

- `sales-ops check` 依次检查配置、数据库连接与服务器版本、迁移版本（数据库当前版本与迁移链最新版本是否一致），在第一个失败处停止。退出码见 `overview.md` 第 3 节。
- `sales-ops seed-demo` 在一个事务中写入演示项目 `DEMO-01`，打印各表行数；项目已存在时不写入。表不存在时提示先执行迁移。

## 8. 测试

- 测试连接真实的 PostgreSQL，不用 SQLite 或模拟对象代替。
- 测试库守卫：库名不以 `_test` 结尾时整轮测试终止。
- 数据库连不上或缺少配置时，整轮测试以说明原因的消息终止，不跳过。
- 会话级：测试库不存在时创建，并迁移到最新。
- 函数级 `session`：每个测试在一个外层事务中运行，Session 以保存点方式加入（被测代码的 `commit` 只释放保存点），测试结束时外层事务回滚。
- 迁移测试：在每次重建的空库 `<库名>_migrations_test` 上执行 `upgrade head → downgrade base → upgrade head`；在测试库上比较模型与最新迁移，要求无差异；数据库中的 CHECK 约束与模型逐名一致，枚举 CHECK 的取值与 `vocab.py` 一致；外键列都有索引；约束与索引名不超过 63 个字符。
- 约束测试：每条约束一个用例，在合法数据（`tests/builders.py`）上只改一处，断言错误中出现那条约束的名字。删除规则另有测试。
- ER 一致性测试：解析 `business-model.mmd`，核对表、列、类型与主键、外键、唯一标记。
