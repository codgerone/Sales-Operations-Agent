# 业务枚举取值的含义

最后更新：2026-12-29（V1.4）

**摘要**：业务台账中每个枚举的取值与含义。取值清单以 `src/sales_ops/ledger/vocab.py` 为准，数据库 CHECK 约束由它生成；本文只写含义与判定口径，规则编号指 `business-rules.md`。

## 贸易术语 `Incoterm`（`incoterm`）

Incoterms 2020 的 11 个值：EXW、FCA、FAS、FOB、CFR、CIF、CPT、CIP、DAP、DPU、DDP。交付点与按时交付看哪个日期见规则 8.8。D 组 = DAP、DPU、DDP。

## 产品类型 `ProductType`（`product_type`，规则 8.1）

| 取值 | 含义 |
|---|---|
| `goods` | 货物 |
| `software` | 软件 |
| `service` | 部署与服务 |
| `engineering` | 工程 |

## 款项类型 `PaymentType`（`payment_type`，规则 7.1、7.2）

| 取值 | 含义 | 卡住的执行步骤 |
|---|---|---|
| `advance` | 预付款 | 到账后才能排产 |
| `pre_shipment` | 发货前款 | 到账后才能出运 |
| `on_delivery` | 到货款 | 不卡 |
| `on_acceptance` | 验收款 | 不卡 |
| `progress` | 进度款 | 不卡 |
| `other` | 其他 | 不卡 |

## 付款条款的适用范围 `AppliesTo`（`applies_to`，规则 7.4）

| 取值 | 含义 | 订单上展开为 |
|---|---|---|
| `each_order` | 每张订单 | 每张订单一个节点 |
| `each_batch` | 每一批 | 每批一个节点 |
| `one_batch` | 指定的一批（`contract_delivery_id`） | 该批一个节点 |

## 付款金额的确定方式 `AmountMethod`（`amount_method`，规则 7.5）

| 取值 | 含义 |
|---|---|
| `percent` | 按比例（`percent` 必填） |
| `fixed` | 固定金额（`amount` 必填） |
| `balance` | 余款：总额减去其他各期 |

## 起算事件 `AnchorEvent`（`due_anchor`、`anchor_event`，规则 7.11）

天数一律按自然日计算。

| 取值 | 含义 | 发生日期取自 |
|---|---|---|
| `contract_signed` | 合同签订 | 引入该行的合同版本的签署日（5.5） |
| `order_issued` | 订单下达 | 引入该行的订单版本的下达日（5.5） |
| `payment_received` | 某期款到账 | 所指节点累计到账达到应收金额的那一天（7.9） |
| `shipped` | 交出 | `shipment.shipped_on` |
| `arrived` | 到达目的港 | `shipment.arrived_on` |
| `delivered` | 送达指定地点 | `shipment_batch.delivered_on` |
| `installed` | 安装完成 | 交付事件 `installed` 的日期 |
| `commissioned` | 上线投运 | 交付事件 `commissioned` 的日期 |
| `accepted` | 验收 | 交付事件 `accepted` 的日期 |

## 订单层的来源 `Source`（`source`，规则 3.3）

| 取值 | 含义 |
|---|---|
| `order` | 订单写明 |
| `contract` | 订单没写，从合同传导 |
| `contract_and_order` | 必须结合合同与订单才能得出 |

## 订单种类 `OrderKind`（`kind`，规则 4.2）

| 取值 | 含义 |
|---|---|
| `customer` | 客户下达的订单 |
| `contract` | 只有合同、客户不另下订单时，由合同生成；没有订单号，必须指向合同 |

## 待补文件 `Awaiting`（`project.awaiting`，规则 4.1）

| 取值 | 含义 |
|---|---|
| `contract` | 用户确认还有合同待补 |
| `order` | 用户确认还有订单待补 |

空 = 没有待补文件。

## 变更类型 `ChangeType`（`change_type`，规则 5.1）

| 取值 | 含义 | 改前 / 改后 |
|---|---|---|
| `added` | 新增一行 | 无 / 整行 |
| `modified` | 修改一行 | 整行 / 整行 |
| `removed` | 删除一行 | 整行 / 无 |

## 交付事件类型 `DeliveryEventType`（`event_type`，规则 8.5、8.6）

| 取值 | 含义 |
|---|---|
| `installed` | 安装完成 |
| `commissioned` | 上线投运 |
| `accepted` | 验收 |

每批每种最多一次。

## 审计路径 `AuditPath`（`audit_operation.path`，规则 9.5）

| 取值 | 含义 |
|---|---|
| `manual` | 手工登记（API） |

导入流程与 Agent 的路径在各自的版本中增加。

## 审计动作 `AuditAction`（`audit_change.action`，规则 9.5）

| 取值 | 含义 | 改前 / 改后 |
|---|---|---|
| `create` | 新建一条记录 | 无 / 整行 |
| `update` | 修改一条记录 | 整行 / 整行 |
| `delete` | 删除一条记录 | 整行 / 无 |
