"""任务目录：AI 的可行动边界。

这是「可控性」与「智能性」的切分点：
- 规则负责：这是什么任务（task_type）、必须有哪些证据、允许哪些动作。
- AI 负责：在允许的动作里选一个，并填好参数（措辞、时限、升级对象）。

为什么不让 AI 自由发挥：执行型系统的动作会改真实状态，
目录之外的动作必须一律拒绝，否则「幻觉」就变成「事故」。

三个内置任务类型：
- order_delayed  订单物流超时
- inventory_low  库存低于安全线
- task_overdue   任务延期未完成
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..models import Employee, Inventory, Order, Task


@dataclass
class Evidence:
    """决策依据：全部来自确定性计算，不含任何模型生成内容。"""

    data: dict[str, Any]
    missing: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing


@dataclass
class TaskDefinition:
    """一个任务类型的完整定义。"""

    task_type: str
    display_name: str
    # 事件进来后，怎么从业务库取到这个对象的证据
    evidence_builder: Callable[[Session, str], Evidence]
    # 必须有值的证据字段，缺失则拒绝执行（不是让 AI 猜）
    required_evidence: tuple[str, ...]
    # 允许的动作：动作名 -> 元数据
    allowed_actions: dict[str, dict[str, Any]]
    # 显式禁止的动作，用于告诉模型「这些不存在」，防幻觉
    forbidden_actions: tuple[str, ...] = ()
    # 幂等时间窗（小时）：同一对象同一动作在该窗口内只做一次
    idempotency_window_hours: int = 24
    # 核销：执行后多久回查、回查什么
    reconcile_after_hours: int = 24
    reconcile_check: Callable[[Session, str], tuple[bool, dict[str, Any]]] | None = None

    def action_names(self) -> list[str]:
        return list(self.allowed_actions.keys())

    def is_allowed(self, action: str) -> bool:
        return action in self.allowed_actions

    def action_requires(self, action: str) -> list[str]:
        meta = self.allowed_actions.get(action, {})
        return list(meta.get("requires", []))


# ============================================================
# 证据构建器：把业务事实整理成 Agent 可读的结构
# ============================================================
def build_order_delayed_evidence(db: Session, order_no: str) -> Evidence:
    order = db.query(Order).filter(Order.order_no == order_no).first()
    if order is None:
        return Evidence(
            data={"order_no": order_no, "exists": False},
            missing=["order_no"],
            facts=[f"订单 {order_no} 不存在"],
        )

    today = date.today()
    days_overdue = 0
    expected = ""
    for l in order.logistics:
        if l.expected_date:
            expected = l.expected_date.isoformat()
            if l.expected_date < today and order.status != "delivered":
                days_overdue = max(days_overdue, (today - l.expected_date).days)

    open_tickets = [t for t in order.tickets if t.status == "open"]
    data = {
        "order_no": order.order_no,
        "exists": True,
        "status": order.status,
        "amount": order.amount,
        "product_id": order.product_id,
        "expected_date": expected,
        "days_overdue": days_overdue,
        "open_ticket_count": len(open_tickets),
        "ticket_reasons": [t.reason for t in open_tickets],
        # 客户联系方式缺失：真实系统应查 CRM，这里显式标注，让 Agent 知道不能通知客户
        "customer_contact": "",
    }
    facts = [
        f"订单 {order.order_no} 当前状态 {order.status}，金额 {order.amount} 元",
        f"逾期 {days_overdue} 天（预计送达 {expected or '未设置'}）",
        f"未关闭工单 {len(open_tickets)} 条",
    ]

    missing = []
    if not order.order_no:
        missing.append("order_no")
    if days_overdue == 0 and order.status != "delayed":
        # 数据上不构成延迟：这是「证据不支持执行」，要让 Agent 知道
        missing.append("delay_evidence")

    return Evidence(data=data, missing=missing, facts=facts)


def build_inventory_low_evidence(db: Session, product_id: str) -> Evidence:
    item = db.query(Inventory).filter(Inventory.product_id == product_id).first()
    if item is None:
        return Evidence(
            data={"product_id": product_id, "exists": False},
            missing=["product_id"],
            facts=[f"商品 {product_id} 不在库存表中"],
        )
    gap = item.safety_stock - item.quantity
    data = {
        "product_id": item.product_id,
        "exists": True,
        "product_name": item.product_name,
        "quantity": item.quantity,
        "safety_stock": item.safety_stock,
        "gap": gap,
        "is_low": item.quantity < item.safety_stock,
        "supplier_contact": "",
    }
    facts = [
        f"{item.product_name}({item.product_id}) 当前库存 {item.quantity}，"
        f"安全库存 {item.safety_stock}，缺口 {gap}"
    ]
    missing = [] if item.quantity < item.safety_stock else ["low_stock_evidence"]
    return Evidence(data=data, missing=missing, facts=facts)


def build_task_overdue_evidence(db: Session, task_id_str: str) -> Evidence:
    try:
        task_id = int(task_id_str)
    except (TypeError, ValueError):
        return Evidence(
            data={"task_id": task_id_str, "exists": False},
            missing=["task_id"],
            facts=[f"任务编号非法: {task_id_str}"],
        )
    task = db.query(Task).filter(Task.id == task_id).first()
    if task is None:
        return Evidence(
            data={"task_id": task_id, "exists": False},
            missing=["task_id"],
            facts=[f"任务 {task_id} 不存在"],
        )
    now = datetime.now()
    overdue_days = 0
    if task.deadline and task.status != "completed" and task.deadline < now:
        overdue_days = (now - task.deadline).days
    employee = db.query(Employee).filter(Employee.id == task.employee_id).first()
    data = {
        "task_id": task.id,
        "exists": True,
        "title": task.title,
        "status": task.status,
        "department": employee.department if employee else "",
        "assignee": employee.name if employee else "",
        "deadline": task.deadline.isoformat() if task.deadline else "",
        "overdue_days": overdue_days,
    }
    facts = [
        f"任务「{task.title}」状态 {task.status}，"
        f"负责人 {data['assignee']}（{data['department']}），逾期 {overdue_days} 天"
    ]
    missing = [] if overdue_days > 0 else ["overdue_evidence"]
    return Evidence(data=data, missing=missing, facts=facts)


# ============================================================
# 核销检查器：执行后回查「问题真的解决了吗」
# ============================================================
def check_order_reconciled(db: Session, order_no: str) -> tuple[bool, dict[str, Any]]:
    """订单延迟任务的核销判据：至少存在一条 open 工单，且订单不再是 delayed。"""
    order = db.query(Order).filter(Order.order_no == order_no).first()
    if order is None:
        return False, {"reason": "订单不存在"}
    open_tickets = [t for t in order.tickets if t.status == "open"]
    still_delayed = order.status == "delayed"
    actual = {
        "order_status": order.status,
        "open_tickets": len(open_tickets),
        "still_delayed": still_delayed,
    }
    # 工单已建是「动作生效」，订单不再 delayed 才是「问题解决」
    ok = len(open_tickets) > 0 and not still_delayed
    return ok, actual


def check_inventory_reconciled(db: Session, product_id: str) -> tuple[bool, dict[str, Any]]:
    item = db.query(Inventory).filter(Inventory.product_id == product_id).first()
    if item is None:
        return False, {"reason": "商品不存在"}
    actual = {
        "quantity": item.quantity,
        "safety_stock": item.safety_stock,
        "is_low": item.quantity < item.safety_stock,
    }
    return (not actual["is_low"]), actual


# ============================================================
# 目录定义
# ============================================================
TASK_CATALOG: dict[str, TaskDefinition] = {
    "order_delayed": TaskDefinition(
        task_type="order_delayed",
        display_name="订单物流超时",
        evidence_builder=build_order_delayed_evidence,
        required_evidence=("order_no", "days_overdue"),
        allowed_actions={
            "create_ticket": {
                "tool": "create_ticket",
                "risk": "L1",
                "description": "为订单创建异常工单，交物流部跟进",
            },
            "notify_customer": {
                "tool": "send_notification",
                "risk": "L1",
                "description": "向客户发送延误说明与新的预计时间",
                "requires": ["customer_contact"],
            },
            "escalate_supervisor": {
                "tool": "create_todo",
                "risk": "L1",
                "description": "创建待办并升级给主管，用于严重超时或客户投诉风险",
            },
            "update_expected_date": {
                "tool": "update_expected_date",
                "risk": "L1",
                "description": "调整订单预计送达日期，仅在原日期明显失真时使用",
            },
            "mark_order_compensated": {
                "tool": "mark_order_compensated",
                "risk": "L2",
                "description": "登记赔付，涉及金额，必须人工确认",
            },
        },
        forbidden_actions=("refund", "cancel_order", "delete_order", "change_price"),
        idempotency_window_hours=24,
        reconcile_after_hours=24,
        reconcile_check=check_order_reconciled,
    ),
    "inventory_low": TaskDefinition(
        task_type="inventory_low",
        display_name="库存低于安全线",
        evidence_builder=build_inventory_low_evidence,
        required_evidence=("product_id", "gap"),
        allowed_actions={
            "create_todo": {
                "tool": "create_todo",
                "risk": "L1",
                "description": "创建补货待办并指派采购负责人",
            },
            "send_notification": {
                "tool": "send_notification",
                "risk": "L1",
                "description": "通知采购部门该商品需要补货",
            },
            "escalate_supervisor": {
                "tool": "create_todo",
                "risk": "L1",
                "description": "缺口过大时升级给供应链主管",
            },
        },
        forbidden_actions=("place_purchase_order", "change_price", "delete_product"),
        idempotency_window_hours=48,
        reconcile_after_hours=48,
        reconcile_check=check_inventory_reconciled,
    ),
    "task_overdue": TaskDefinition(
        task_type="task_overdue",
        display_name="任务延期未完成",
        evidence_builder=build_task_overdue_evidence,
        required_evidence=("task_id", "overdue_days"),
        allowed_actions={
            "remind_owner": {
                "tool": "send_notification",
                "risk": "L1",
                "description": "提醒任务负责人尽快完成",
            },
            "escalate_supervisor": {
                "tool": "create_todo",
                "risk": "L1",
                "description": "升级给部门主管跟进",
            },
            "create_todo": {
                "tool": "create_todo",
                "risk": "L1",
                "description": "为该任务创建跟进待办",
            },
        },
        forbidden_actions=("reassign_task", "delete_task", "mark_completed"),
        idempotency_window_hours=24,
        reconcile_after_hours=24,
    ),
}


def get_task_definition(task_type: str) -> TaskDefinition | None:
    return TASK_CATALOG.get(task_type)


def list_task_types() -> list[dict[str, str]]:
    return [
        {
            "task_type": t.task_type,
            "display_name": t.display_name,
            "actions": ", ".join(t.action_names()),
        }
        for t in TASK_CATALOG.values()
    ]