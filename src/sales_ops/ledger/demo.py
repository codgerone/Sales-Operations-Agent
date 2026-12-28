"""演示用的种子数据：一个虚构项目从签约、改合同、下单到生产、出运、交付、收款的全过程，供验收与演示。

项目 DEMO-01 #4（示例项目：安第斯配电计量改造）。币种都是 USD；公司、编号、金额均为虚构。

#数字 是这条记录在开发库中的 id（2026-12-28 查得）。各表的 id 各自编号，所以客户、合同、订单都有 #7。
删除后重新写入，id 会变，届时从 `GET /projects/{id}` 重新取，并更新这里。

一、现状
- 客户 A #7：两批都已送达并安装，第 2 批已验收，第 1 批还没有验收；应收 96000，已收 86400，
  余款 9600（节点 #22）逾期未收。
- 客户 B #8：货已装船，应收 20000，已全部收齐。
- 产品：电表 EM300 #10，集中器 DC20 #11，软件 MDM-1 #12。

二、客户 A #7：Andina Distribución Eléctrica S.A.C.（秘鲁），DAP Lima
- 合同 AND-2026-001 #7：2026-01-10 签订，总额 66000；2026-02-20 补充合同（第 2 版）把电表从
  1000 台加到 1200 台，新增软件 1 套，总额变为 96000。
- 订单 PO-AND-0001 #7（2026-03-01，依据合同第 2 版），总额 96000：
    明细 #16  电表     1200 台 × 50    = 60000
    明细 #17  集中器     20 台 × 800   = 16000
    明细 #18  软件        1 套 × 20000 = 20000（订单没写，从合同传导）
- 交付：两批同一次出运 SHP-2026-0001 #3，2026-04-25 交出，2026-05-28 到港
    第 1 批 #10：交期 2026-05-17，送达 2026-06-02（晚交），安装 2026-06-20（事件 #5），未验收
      批次明细：电表 600 #24，集中器 10 #25
    第 2 批 #11：交期 2026-06-30，送达 2026-06-10（按时），安装 2026-07-05（事件 #6），
      验收 2026-08-10（事件 #7）
      批次明细：电表 600 #26，集中器 10 #27，软件 1 #28
- 收款：
    付款节点            应收    已收    未收   到期日
    #19 预付款 30%      28800   28800   0      2026-03-16
    #20 第 1 批到货款   22800   22800   0      2026-07-02
    #21 第 2 批到货款   34800   34800   0      2026-07-10
    #22 验收后余款      9600    0       9600   2026-09-09
    到账 #6：2026-03-12，20000，分给 #19
    到账 #7：2026-03-18，8800，分给 #19
    到账 #8：2026-06-25，57600，分给 #20（22800）和 #21（34800）
    请款：#19 一次（请款 #8），#20 一次（#9），#21 一次（#10），
      #22 两次（#11 2026-08-12，#12 2026-09-15）

三、客户 B #8：Austral Minería SpA（智利），FOB Shanghai
- 合同 AUS-2026-007 #8：2026-02-05 签订，总额 20000。
- 订单 #8：客户不另下订单，系统按合同生成，没有订单号：
    明细 #19  电表      300 台 × 52    = 15600
    明细 #20  集中器      5 台 × 880   = 4400
- 交付：出运 SHP-2026-0002 #4，2026-04-28 装船
    只有一批 #12：交期 2026-05-06，按时。FOB 在装运港完成交付，所以没有到港日、送达日，
      也没有交付事件
      批次明细：电表 300 #29，集中器 5 #30
- 收款：
    付款节点            应收    已收    未收   到期日
    #23 预付款 30%      6000    6000    0      2026-02-15
    #24 发货前款 70%    14000   14000   0      没有
    到账 #9：2026-02-14，6000，分给 #23
    到账 #10：2026-04-24，14000，分给 #24
    请款：#23 一次（请款 #13），#24 一次（#14）

四、生产订单 PRD-2026-0001 #2：2026-03-20 下达，要求 2026-04-20 完成，2026-04-18 完成
    生产明细 #4  电表 1500 台   = A 第 1 批 600（批次明细 #24）+ A 第 2 批 600（#26）+ B 300（#29）
    生产明细 #3  集中器 25 台   = A 第 1 批 10（批次明细 #25）+ A 第 2 批 10（#27）+ B 5（#30）

实现说明：合同层存整合版本，先写原合同，再按补充合同更新并记录改前、改后（规则 5.1）。
起算事件发生后的到期日（due_date）在第 5 阶段由程序计算，这里直接写入。
改动这里的数据时，同步改上面的说明。
"""

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from sales_ops.ledger import models as m

DEMO_PROJECT_CODE = "DEMO-01"

PRODUCTS = [
    ("EM300", "三相智能电表", "goods"),
    ("DC20", "数据集中器", "goods"),
    ("MDM-1", "计量数据管理软件", "software"),
]


class _Writer:
    """写入并 flush（取得数据库生成的 id），同时按表计数。"""

    def __init__(self, s: Session) -> None:
        self.s = s
        self.counts: Counter[str] = Counter()

    def add(self, obj: Any) -> Any:
        self.s.add(obj)
        self.s.flush()
        self.counts[obj.__tablename__] += 1
        return obj


def _row(obj: Any) -> dict[str, Any]:
    """一行的全部业务列（不含 created_at），转换为可存入 JSONB 的值。"""

    def plain(v: Any) -> Any:
        if isinstance(v, Decimal):
            return str(v)
        if isinstance(v, date | datetime):
            return v.isoformat()
        return v

    return {
        attr.key: plain(getattr(obj, attr.key))
        for attr in inspect(obj).mapper.column_attrs
        if attr.key != "created_at"
    }


def _products(w: _Writer) -> dict[str, int]:
    """按型号取已有产品，没有则新建。"""
    ids = {}
    for model, name, product_type in PRODUCTS:
        found = w.s.scalar(select(m.Product.id).where(m.Product.model == model))
        if found is None:
            found = w.add(m.Product(model=model, name=name, product_type=product_type)).id
        ids[model] = found
    return ids


def _customer_a(w: _Writer, project: m.Project, product: dict[str, int]) -> m.CustomerOrder:
    a = w.add(m.Customer(name="Andina Distribución Eléctrica S.A.C.", country="PER"))

    # ---------- 合同第 1 版（原合同） ----------
    c = w.add(
        m.Contract(
            project_id=project.id,
            customer_id=a.id,
            contract_no="AND-2026-001",
            country="PER",
            currency="USD",
            total_amount=Decimal(66000),
            incoterm="DAP",
            delivery_place="Lima",
        )
    )
    v1 = w.add(
        m.ContractVersion(
            contract_id=c.id,
            version_no=1,
            doc_no="AND-2026-001",
            doc_title="供货合同",
            signed_date=date(2026, 1, 10),
        )
    )
    meter = w.add(
        m.ContractItem(
            contract_id=c.id,
            product_id=product["EM300"],
            version_id=v1.id,
            line_no=1,
            description="三相智能电表 EM300，含通信模块",
            quantity=Decimal(1000),
            unit_price=Decimal(50),
            amount=Decimal(50000),
        )
    )
    concentrator = w.add(
        m.ContractItem(
            contract_id=c.id,
            product_id=product["DC20"],
            version_id=v1.id,
            line_no=2,
            description="数据集中器 DC20",
            quantity=Decimal(20),
            unit_price=Decimal(800),
            amount=Decimal(16000),
        )
    )
    # 第 1 批：预付款到账后 60 天；第 2 批：写明日期
    batch1 = w.add(m.ContractDelivery(contract_id=c.id, version_id=v1.id, batch_no=1))
    batch2 = w.add(
        m.ContractDelivery(
            contract_id=c.id, version_id=v1.id, batch_no=2, due_date=date(2026, 6, 30)
        )
    )

    def line(batch: m.ContractDelivery, item: m.ContractItem, qty: str) -> m.ContractDeliveryLine:
        return w.add(
            m.ContractDeliveryLine(
                contract_id=c.id,
                contract_delivery_id=batch.id,
                contract_item_id=item.id,
                quantity=Decimal(qty),
            )
        )

    line(batch1, meter, "600")
    line(batch1, concentrator, "10")
    batch2_meter = line(batch2, meter, "400")
    line(batch2, concentrator, "10")

    advance = w.add(
        m.ContractPaymentTerm(
            contract_id=c.id,
            version_id=v1.id,
            seq=1,
            payment_type="advance",
            name="预付款",
            applies_to="each_order",
            amount_method="percent",
            percent=Decimal(30),
            anchor_event="order_issued",
            offset_days=15,
            method="电汇",
        )
    )
    w.add(
        m.ContractPaymentTerm(
            contract_id=c.id,
            version_id=v1.id,
            seq=2,
            payment_type="on_delivery",
            name="到货款",
            applies_to="each_batch",
            amount_method="percent",
            percent=Decimal(60),
            anchor_event="delivered",
            offset_days=30,
            method="电汇",
        )
    )
    w.add(
        m.ContractPaymentTerm(
            contract_id=c.id,
            version_id=v1.id,
            seq=3,
            payment_type="on_acceptance",
            name="验收后付余款 10%",
            applies_to="one_batch",
            contract_delivery_id=batch2.id,
            amount_method="balance",
            percent=Decimal(10),
            anchor_event="accepted",
            offset_days=30,
            method="电汇",
        )
    )
    batch1.due_anchor, batch1.due_offset_days = "payment_received", 60
    batch1.anchor_payment_term_id = advance.id
    w.s.flush()

    # ---------- 补充合同（第 2 版）：电表 1000 → 1200 台（第 2 批多 200 台），新增软件 1 套 ----------
    v2 = w.add(
        m.ContractVersion(
            contract_id=c.id,
            version_no=2,
            doc_no="AND-2026-001-S1",
            doc_title="补充合同",
            signed_date=date(2026, 2, 20),
        )
    )
    before = {obj: _row(obj) for obj in (c, meter, batch2_meter)}
    c.total_amount = Decimal(96000)
    meter.quantity, meter.amount = Decimal(1200), Decimal(60000)
    batch2_meter.quantity = Decimal(600)
    w.s.flush()
    software = w.add(
        m.ContractItem(
            contract_id=c.id,
            product_id=product["MDM-1"],
            version_id=v2.id,
            line_no=3,
            description="计量数据管理软件 MDM-1，含一年维护",
            quantity=Decimal(1),
            unit_price=Decimal(20000),
            amount=Decimal(20000),
        )
    )
    batch2_software = line(batch2, software, "1")

    for obj, old in before.items():
        w.add(
            m.ContractChange(
                contract_version_id=v2.id,
                table_name=obj.__tablename__,
                row_id=obj.id,
                change_type="modified",
                before=old,
                after=_row(obj),
            )
        )
    for obj in (software, batch2_software):
        w.add(
            m.ContractChange(
                contract_version_id=v2.id,
                table_name=obj.__tablename__,
                row_id=obj.id,
                change_type="added",
                after=_row(obj),
            )
        )

    terms = {
        t.seq: t for t in w.s.scalars(select(m.ContractPaymentTerm).filter_by(contract_id=c.id))
    }

    # ---------- 客户订单（依据合同第 2 版） ----------
    o = w.add(
        m.CustomerOrder(
            project_id=project.id,
            customer_id=a.id,
            contract_id=c.id,
            kind="customer",
            order_no="PO-AND-0001",
            country="PER",
            currency="USD",
            total_amount=Decimal(96000),
            incoterm="DAP",
            delivery_place="Lima",
        )
    )
    ov = w.add(
        m.OrderVersion(
            order_id=o.id, version_no=1, issued_date=date(2026, 3, 1), contract_version_id=v2.id
        )
    )

    def order_item(
        line_no: int, ci: m.ContractItem, desc: str, qty: str, price: str, source: str
    ) -> m.OrderItem:
        return w.add(
            m.OrderItem(
                order_id=o.id,
                product_id=ci.product_id,
                contract_item_id=ci.id,
                version_id=ov.id,
                line_no=line_no,
                description=desc,
                quantity=Decimal(qty),
                unit_price=Decimal(price),
                amount=Decimal(qty) * Decimal(price),
                source=source,
            )
        )

    # 订单写明电表与集中器；软件订单未列，从合同传导
    o_meter = order_item(1, meter, "EM300 三相智能电表", "1200", "50", "order")
    o_conc = order_item(2, concentrator, "DC20 数据集中器", "20", "800", "order")
    o_soft = order_item(3, software, software.description, "1", "20000", "contract")

    # 第 1 批：数量由订单写明，交期按合同从预付款到账起算 → contract_and_order
    o_batch1 = w.add(
        m.OrderDelivery(
            order_id=o.id,
            contract_delivery_id=batch1.id,
            version_id=ov.id,
            batch_no=1,
            source="contract_and_order",
        )
    )
    o_batch2 = w.add(
        m.OrderDelivery(
            order_id=o.id,
            contract_delivery_id=batch2.id,
            version_id=ov.id,
            batch_no=2,
            due_date=date(2026, 6, 30),
            source="contract",
        )
    )
    for batch, item, qty in [
        (o_batch1, o_meter, "600"),
        (o_batch1, o_conc, "10"),
        (o_batch2, o_meter, "600"),
        (o_batch2, o_conc, "10"),
        (o_batch2, o_soft, "1"),
    ]:
        w.add(
            m.OrderDeliveryLine(
                order_id=o.id,
                order_delivery_id=batch.id,
                order_item_id=item.id,
                quantity=Decimal(qty),
            )
        )

    def node(seq: int, term: m.ContractPaymentTerm, amount: str, **kw: Any) -> m.OrderPaymentNode:
        fields = {
            "order_id": o.id,
            "contract_payment_term_id": term.id,
            "version_id": ov.id,
            "seq": seq,
            "payment_type": term.payment_type,
            "name": term.name,
            "percent": term.percent,
            "amount": Decimal(amount),
            "anchor_event": term.anchor_event,
            "offset_days": term.offset_days,
            "method": term.method,
            "source": "contract",
            **kw,
        }
        return w.add(m.OrderPaymentNode(**fields))

    # 预付款 30%；到货款 60% 按批展开为两个节点；余款按订单总额减去前几期算出 → contract_and_order
    # 到期日按起算事件的发生日写入（见 _facts）：送达 + 30 天、验收 + 30 天
    o_advance = node(1, terms[1], "28800", due_date=date(2026, 3, 16))
    node(2, terms[2], "22800", order_delivery_id=o_batch1.id, due_date=date(2026, 7, 2))
    node(3, terms[2], "34800", order_delivery_id=o_batch2.id, due_date=date(2026, 7, 10))
    node(
        4,
        terms[3],
        "9600",
        order_delivery_id=o_batch2.id,
        due_date=date(2026, 9, 9),
        source="contract_and_order",
    )
    # 第 1 批交期：预付款收齐日（第二笔到账 2026-03-18）+ 60 天
    o_batch1.due_anchor, o_batch1.due_offset_days = "payment_received", 60
    o_batch1.anchor_payment_node_id = o_advance.id
    o_batch1.due_date = date(2026, 5, 17)
    w.s.flush()
    return o


def _customer_b(w: _Writer, project: m.Project, product: dict[str, int]) -> m.CustomerOrder:
    b = w.add(m.Customer(name="Austral Minería SpA", country="CHL"))
    signed = date(2026, 2, 5)

    c = w.add(
        m.Contract(
            project_id=project.id,
            customer_id=b.id,
            contract_no="AUS-2026-007",
            country="PER",  # 业务国家 = 交货目的国，与客户注册国家不同
            currency="USD",
            total_amount=Decimal(20000),
            incoterm="FOB",
            delivery_place="Shanghai",
        )
    )
    v1 = w.add(
        m.ContractVersion(
            contract_id=c.id,
            version_no=1,
            doc_no="AUS-2026-007",
            doc_title="供货合同",
            signed_date=signed,
        )
    )
    meter = w.add(
        m.ContractItem(
            contract_id=c.id,
            product_id=product["EM300"],
            version_id=v1.id,
            line_no=1,
            description="Three-phase smart meter EM300",
            quantity=Decimal(300),
            unit_price=Decimal(52),
            amount=Decimal(15600),
        )
    )
    conc = w.add(
        m.ContractItem(
            contract_id=c.id,
            product_id=product["DC20"],
            version_id=v1.id,
            line_no=2,
            description="Data concentrator DC20",
            quantity=Decimal(5),
            unit_price=Decimal(880),
            amount=Decimal(4400),
        )
    )
    batch = w.add(
        m.ContractDelivery(
            contract_id=c.id,
            version_id=v1.id,
            batch_no=1,
            due_anchor="contract_signed",
            due_offset_days=90,
        )
    )
    for item in (meter, conc):
        w.add(
            m.ContractDeliveryLine(
                contract_id=c.id,
                contract_delivery_id=batch.id,
                contract_item_id=item.id,
                quantity=item.quantity,
            )
        )
    advance = w.add(
        m.ContractPaymentTerm(
            contract_id=c.id,
            version_id=v1.id,
            seq=1,
            payment_type="advance",
            name="Advance payment",
            applies_to="each_order",
            amount_method="percent",
            percent=Decimal(30),
            anchor_event="contract_signed",
            offset_days=10,
            method="T/T",
        )
    )
    pre_shipment = w.add(
        m.ContractPaymentTerm(
            contract_id=c.id,
            version_id=v1.id,
            seq=2,
            payment_type="pre_shipment",
            name="Balance before shipment",
            applies_to="each_order",
            amount_method="percent",
            percent=Decimal(70),
            method="T/T",
        )
    )

    # ---------- 由合同生成的订单（规则 4.2）：没有订单号，各行来源都是合同 ----------
    o = w.add(
        m.CustomerOrder(
            project_id=project.id,
            customer_id=b.id,
            contract_id=c.id,
            kind="contract",
            country=c.country,
            currency=c.currency,
            total_amount=c.total_amount,
            incoterm=c.incoterm,
            delivery_place=c.delivery_place,
        )
    )
    ov = w.add(
        m.OrderVersion(order_id=o.id, version_no=1, issued_date=signed, contract_version_id=v1.id)
    )
    o_batch = w.add(
        m.OrderDelivery(
            order_id=o.id,
            contract_delivery_id=batch.id,
            version_id=ov.id,
            batch_no=1,
            due_date=date(2026, 5, 6),  # 签约日 + 90 天
            due_anchor="contract_signed",
            due_offset_days=90,
            source="contract",
        )
    )
    for item in (meter, conc):
        oi = w.add(
            m.OrderItem(
                order_id=o.id,
                product_id=item.product_id,
                contract_item_id=item.id,
                version_id=ov.id,
                line_no=item.line_no,
                description=item.description,
                quantity=item.quantity,
                unit_price=item.unit_price,
                amount=item.amount,
                source="contract",
            )
        )
        w.add(
            m.OrderDeliveryLine(
                order_id=o.id,
                order_delivery_id=o_batch.id,
                order_item_id=oi.id,
                quantity=oi.quantity,
            )
        )
    for term, amount, due in [
        (advance, "6000", date(2026, 2, 15)),
        (pre_shipment, "14000", None),
    ]:
        w.add(
            m.OrderPaymentNode(
                order_id=o.id,
                contract_payment_term_id=term.id,
                version_id=ov.id,
                seq=term.seq,
                payment_type=term.payment_type,
                name=term.name,
                percent=term.percent,
                amount=Decimal(amount),
                anchor_event=term.anchor_event,
                offset_days=term.offset_days,
                due_date=due,
                method=term.method,
                source="contract",
            )
        )
    return o


def _facts(w: _Writer, project: m.Project, a: m.CustomerOrder, b: m.CustomerOrder) -> None:
    """生产、出运、交付事件、请款与到账。"""

    def batches(o: m.CustomerOrder) -> dict[int, m.OrderDelivery]:
        rows = w.s.scalars(select(m.OrderDelivery).filter_by(order_id=o.id))
        return {d.batch_no: d for d in rows}

    def nodes(o: m.CustomerOrder) -> dict[int, m.OrderPaymentNode]:
        return {n.seq: n for n in w.s.scalars(select(m.OrderPaymentNode).filter_by(order_id=o.id))}

    a_batch, b_batch = batches(a), batches(b)
    a_node, b_node = nodes(a), nodes(b)

    # ---------- 生产：两个客户的电表、集中器各聚合成一行，再分配到各批次明细 ----------
    po = w.add(
        m.ProductionOrder(
            project_id=project.id,
            production_no="PRD-2026-0001",
            issued_on=date(2026, 3, 20),  # 两个客户的预付款都已收齐（规则 7.1）
            required_by=date(2026, 4, 20),
            completed_on=date(2026, 4, 18),
        )
    )
    batch_lines = w.s.execute(
        select(m.OrderDeliveryLine, m.OrderItem.product_id)
        .join(m.OrderItem, m.OrderItem.id == m.OrderDeliveryLine.order_item_id)
        .where(m.OrderDeliveryLine.order_id.in_([a.id, b.id]))
        .order_by(m.OrderDeliveryLine.id)
    ).all()
    goods = w.s.execute(
        select(m.Product.id).where(m.Product.product_type == "goods").order_by(m.Product.model)
    )
    for (product_id,) in goods:
        lines = [odl for odl, pid in batch_lines if pid == product_id]
        if not lines:
            continue
        pl = w.add(
            m.ProductionLine(
                production_order_id=po.id,
                product_id=product_id,
                quantity=sum(odl.quantity for odl in lines),
            )
        )
        for odl in lines:
            w.add(
                m.ProductionAllocation(
                    production_line_id=pl.id, order_delivery_line_id=odl.id, quantity=odl.quantity
                )
            )

    # ---------- 出运：客户 A 的两批合并出运（DAP，各批分别送达）；客户 B 单独出运（FOB） ----------
    shipment_a = w.add(
        m.Shipment(
            project_id=project.id,
            shipment_no="SHP-2026-0001",
            requested_on=date(2026, 4, 10),
            etd=date(2026, 4, 24),
            eta=date(2026, 5, 26),
            bl_no="BL-DEMO-0001",
            shipped_on=date(2026, 4, 25),
            arrived_on=date(2026, 5, 28),
        )
    )
    for batch_no, est, delivered in [
        (1, date(2026, 6, 1), date(2026, 6, 2)),  # 交期 2026-05-17，晚交
        (2, date(2026, 6, 8), date(2026, 6, 10)),  # 交期 2026-06-30，按时
    ]:
        d = a_batch[batch_no]
        w.add(
            m.ShipmentBatch(
                shipment_id=shipment_a.id,
                order_delivery_id=d.id,
                required_delivery_date=d.due_date,
                est_delivered_on=est,
                delivered_on=delivered,
            )
        )
    shipment_b = w.add(
        m.Shipment(
            project_id=project.id,
            shipment_no="SHP-2026-0002",
            requested_on=date(2026, 4, 15),
            etd=date(2026, 4, 27),
            bl_no="BL-DEMO-0002",
            shipped_on=date(2026, 4, 28),  # 提单装船日；FOB 由买方订舱，没有到港信息
        )
    )
    w.add(
        m.ShipmentBatch(
            shipment_id=shipment_b.id,
            order_delivery_id=b_batch[1].id,
            required_delivery_date=b_batch[1].due_date,
        )
    )

    # ---------- 交付事件：客户 A 两批安装，第 2 批验收 ----------
    for batch_no, event_type, on, ref_no, note in [
        (1, "installed", date(2026, 6, 20), None, None),
        (2, "installed", date(2026, 7, 5), None, None),
        (2, "accepted", date(2026, 8, 10), "ACC-DEMO-0001", "验收通过，遗留 3 台电表待更换"),
    ]:
        w.add(
            m.DeliveryEvent(
                order_delivery_id=a_batch[batch_no].id,
                event_type=event_type,
                occurred_on=on,
                ref_no=ref_no,
                note=note,
            )
        )

    # ---------- 请款：余款节点请款两次 ----------
    for n, on, invoice_no in [
        (a_node[1], date(2026, 3, 2), "INV-DEMO-001"),
        (a_node[2], date(2026, 6, 12), "INV-DEMO-002"),
        (a_node[3], date(2026, 6, 12), "INV-DEMO-003"),
        (a_node[4], date(2026, 8, 12), "INV-DEMO-004"),
        (a_node[4], date(2026, 9, 15), "INV-DEMO-004"),  # 到期未付，再次请款
        (b_node[1], date(2026, 2, 6), "INV-DEMO-005"),
        (b_node[2], date(2026, 4, 20), "INV-DEMO-006"),
    ]:
        w.add(m.PaymentRequest(order_payment_node_id=n.id, requested_on=on, invoice_no=invoice_no))

    # ---------- 到账与分配 ----------
    def receipt(o: m.CustomerOrder, on: date, ref: str, *allocations: tuple[int, str]) -> None:
        node = a_node if o is a else b_node
        total = sum(Decimal(amount) for _, amount in allocations)
        r = w.add(
            m.PaymentReceipt(
                customer_id=o.customer_id,
                received_on=on,
                currency=o.currency,
                amount=total,
                bank_ref=ref,
            )
        )
        for seq, amount in allocations:
            w.add(
                m.ReceiptAllocation(
                    receipt_id=r.id, order_payment_node_id=node[seq].id, amount=Decimal(amount)
                )
            )

    receipt(a, date(2026, 3, 12), "BANK-DEMO-001", (1, "20000"))  # 预付款分两笔到账
    receipt(a, date(2026, 3, 18), "BANK-DEMO-002", (1, "8800"))
    receipt(a, date(2026, 6, 25), "BANK-DEMO-003", (2, "22800"), (3, "34800"))  # 一笔分给两个节点
    receipt(b, date(2026, 2, 14), "BANK-DEMO-004", (1, "6000"))
    receipt(b, date(2026, 4, 24), "BANK-DEMO-005", (2, "14000"))  # 发货前款到账后出运（规则 7.1）
    # 客户 A 的余款节点（9600，到期 2026-09-09）没有到账：逾期未收


def seed_demo(s: Session) -> Counter[str] | None:
    """写入演示项目，返回各表写入的行数；项目编号已存在时不写入，返回 None。

    调用方负责事务：写入中途失败时整体回滚，不会留下半个项目。
    """
    if s.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE)) is not None:
        return None
    w = _Writer(s)
    project = w.add(m.Project(code=DEMO_PROJECT_CODE, name="示例项目：安第斯配电计量改造"))
    product = _products(w)
    a = _customer_a(w, project, product)
    b = _customer_b(w, project, product)
    _facts(w, project, a, b)
    return w.counts
