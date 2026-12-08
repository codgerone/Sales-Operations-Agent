"""演示用的种子数据：一个虚构项目的约定部分（合同层与订单层），供验收与演示。

项目 DEMO-01 有两个客户：
- 客户 A：合同第 1 版（2 个明细、2 批，3 期付款条款），补充合同（第 2 版）增加数量并新增 1 个明细；
  依据该合同下达的客户订单，明细、批次、节点的来源三种取值都出现，按批的条款展开为每批一个节点。
- 客户 B：只有合同、客户不另下订单，按合同生成的订单（kind = contract），贸易术语为 FOB。

公司、编号、金额均为虚构。合同层存整合版本：先写原合同，再按补充合同更新并记录改前、改后（规则 5.1）。
起算事件发生后的到期日（due_date）在第 5 阶段由程序计算，这里直接写入。
"""

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from sales_ops.business import models as m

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


def _customer_a(w: _Writer, project: m.Project, product: dict[str, int]) -> None:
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
    o_advance = node(1, terms[1], "28800", due_date=date(2026, 3, 16))
    node(2, terms[2], "22800", order_delivery_id=o_batch1.id)
    node(3, terms[2], "34800", order_delivery_id=o_batch2.id)
    node(4, terms[3], "9600", order_delivery_id=o_batch2.id, source="contract_and_order")
    o_batch1.due_anchor, o_batch1.due_offset_days = "payment_received", 60
    o_batch1.anchor_payment_node_id = o_advance.id
    w.s.flush()


def _customer_b(w: _Writer, project: m.Project, product: dict[str, int]) -> None:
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


def seed_demo(s: Session) -> Counter[str] | None:
    """写入演示项目，返回各表写入的行数；项目编号已存在时不写入，返回 None。

    调用方负责事务：写入中途失败时整体回滚，不会留下半个项目。
    """
    if s.scalar(select(m.Project.id).where(m.Project.code == DEMO_PROJECT_CODE)) is not None:
        return None
    w = _Writer(s)
    project = w.add(m.Project(code=DEMO_PROJECT_CODE, name="示例项目：安第斯配电计量改造"))
    product = _products(w)
    _customer_a(w, project, product)
    _customer_b(w, project, product)
    return w.counts
