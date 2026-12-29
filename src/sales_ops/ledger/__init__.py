"""业务台账模块：主数据、合同层、订单层与事实的模型、读写服务。"""

from sales_ops.ledger import audit as audit  # 登记审计的钩子，任何用到台账模型的代码都绕不过它
