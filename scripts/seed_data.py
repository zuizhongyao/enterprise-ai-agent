"""初始化模拟业务数据（替代真实 ERP 系统）。

运行：python scripts/seed_data.py
"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.database import SessionLocal, Base, engine
from backend.models import (
    FinanceRecord, Order, Inventory, Logistics, ExceptionTicket,
    Employee, Task, User, AgentLog, Report, BusinessPolicy,
)


# 经营规程：阈值口径的单一来源。Agent 判异常前先查这里，才算「有据可依」。
DEFAULT_POLICIES = [
    ("logistics.delay_threshold_days", "1", "int", "logistics",
     "预计送达日期超过今天即判定为延迟"),
    ("logistics.severe_delay_days", "5", "int", "logistics",
     "逾期超过 5 天视为严重延迟，需升级主管"),
    ("logistics.compensation_threshold", "5000", "float", "logistics",
     "订单金额超过 5000 元的赔付需人工审批（L2）"),
    ("inventory.safety_stock_check", "true", "bool", "inventory",
     "库存低于安全库存即产生补货任务"),
    ("inventory.severe_gap_ratio", "0.5", "float", "inventory",
     "缺口超过安全库存 50% 视为严重缺货，需升级供应链主管"),
    ("operations.overdue_notify_days", "1", "int", "operations",
     "任务逾期超过 1 天触发提醒"),
    ("operations.overdue_escalate_days", "5", "int", "operations",
     "任务逾期超过 5 天升级部门主管"),
    ("finance.ar_overdue_days", "30", "int", "finance",
     "应收账款逾期超过 30 天进入催收流程"),
]


def seed_policies(db) -> int:
    """幂等写入经营规程：已存在则不覆盖（允许人工调整过阈值）。"""
    created = 0
    for key, value, vtype, category, desc in DEFAULT_POLICIES:
        exists = db.query(BusinessPolicy).filter(BusinessPolicy.key == key).first()
        if exists:
            continue
        db.add(
            BusinessPolicy(
                key=key, value=value, value_type=vtype, category=category, description=desc
            )
        )
        created += 1
    db.commit()
    return created


def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        policy_created = seed_policies(db)
        if policy_created:
            print(f"经营规程初始化 {policy_created} 条")

        if db.query(Order).count() > 0:
            print("数据已存在，跳过业务数据初始化。")
            return

        today = date.today()

        # 财务记录
        finance = [
            FinanceRecord(date=today - timedelta(days=d), category=cat,
                          amount=amt, type=typ, description=desc)
            for d, cat, amt, typ, desc in [
                (1, "销售收入", 128000, "income", "产品A销售"),
                (2, "销售收入", 96000, "income", "产品B销售"),
                (3, "物流成本", 18500, "expense", "本月运输费"),
                (5, "人力成本", 42000, "expense", "工资发放"),
                (8, "销售收入", 152000, "income", "产品A销售"),
                (12, "运营成本", 12000, "expense", "办公场地"),
            ]
        ]
        db.add_all(finance)

        # 订单 + 物流 + 异常工单
        for i, (no, status, amount) in enumerate([
            ("ORD-2026-001", "delivered", 5000),
            ("ORD-2026-002", "in_transit", 3200),
            ("ORD-2026-003", "delayed", 7800),
            ("ORD-2026-004", "delivered", 2100),
            ("ORD-2026-005", "delayed", 6400),
        ]):
            order = Order(order_no=no, product_id=f"P-{100+i}", amount=amount, status=status)
            order.logistics = [
                Logistics(
                    tracking_status=status,
                    tracking_no=f"TRK-{no[-3:]}",
                    location="上海转运中心",
                    expected_date=today - timedelta(days=2) if status == "delayed" else today + timedelta(days=2),
                )
            ]
            db.add(order)
            if status == "delayed":
                db.add(ExceptionTicket(order=order, reason="物流超时，超过预计送达日期", severity="high", assignee="物流部"))

        # 库存
        db.add_all([
            Inventory(product_id=f"P-{100+i}", product_name=f"产品{i+1}", quantity=q, safety_stock=50)
            for i, q in enumerate([120, 30, 200, 45, 8])
        ])

        # 员工 + 任务
        for dept, names in [("技术部", ["张三", "李四"]), ("市场部", ["王五"]), ("物流部", ["赵六"])]:
            for j, name in enumerate(names):
                emp = Employee(employee_id=f"E-{dept}-{j+1}", name=name, department=dept)
                emp.tasks = [
                    Task(title=f"{name}的日常任务A", status="completed",
                         deadline=datetime.now() - timedelta(days=1),
                         completed_at=datetime.now() - timedelta(days=2)),
                    Task(title=f"{name}的紧急任务B", status="pending",
                         deadline=datetime.now() - timedelta(days=3)),
                ]
                db.add(emp)

        db.add(User(name="管理员", role="admin"))
        db.commit()
        print("✅ 模拟数据初始化完成：财务6条 / 订单5条 / 库存5条 / 异常工单2条 / 任务若干")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
