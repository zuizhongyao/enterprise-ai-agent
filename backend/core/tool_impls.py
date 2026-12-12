"""执行型工具实现：AI 能动用的财务/物流/运营能力。

设计铁律：
1. 工具是 AI 与业务系统之间唯一的通道——Agent 永远不直接操作数据库。
2. 每个工具必须声明风险等级，等级由服务端定义，模型说了不算。
3. 写操作必须幂等（同一次任务重复执行不产生第二条副作用）。
4. 不真发短信/邮件，所有对外动作落 notifications 表——可查、可核销、可撤销。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..models import (
    BusinessPolicy,
    ExceptionTicket,
    FollowupTask,
    Inventory,
    Notification,
    Order,
)
from .tool_registry import ToolResult, ToolSpec, tool_registry


@dataclass
class ToolContext:
    """工具执行上下文：由执行器注入，不暴露给模型。

    携带 task_no 是为了让写操作能回填任务号，从而支持「超时后用幂等键反查」。
    """

    db: Session
    task_no: str = ""
    task_type: str = ""
    trigger_ref: str = ""


# ============================================================
# 参数模型：所有参数走 Pydantic 强校验，非法参数在进门处就被拒
# ============================================================
class QueryOrderParams(BaseModel):
    order_no: str = Field(description="订单号，如 ORD-2026-003")


class QueryInventoryParams(BaseModel):
    product_id: str = Field(default="", description="商品编号；留空则返回全部库存")


class QueryFinanceParams(BaseModel):
    days: int = Field(default=30, ge=1, le=365, description="回看天数")


class QueryTicketsParams(BaseModel):
    order_no: str = Field(default="", description="按订单号过滤；留空返回全部未关闭工单")


class QueryPolicyParams(BaseModel):
    category: str = Field(default="", description="规程类别，如 logistics / finance；留空返回全部")


class CreateTicketParams(BaseModel):
    order_no: str = Field(description="订单号")
    reason: str = Field(min_length=2, max_length=200, description="异常原因")
    severity: str = Field(default="medium", description="high / medium / low")
    assignee: str = Field(default="物流部", description="责任人")


class SendNotificationParams(BaseModel):
    recipient: str = Field(description="接收方（客户名或岗位）")
    subject: str = Field(min_length=2, max_length=100, description="标题")
    body: str = Field(min_length=2, max_length=1000, description="正文，须包含事实依据")
    channel: str = Field(default="internal", description="internal / email / sms / im")


class CreateTodoParams(BaseModel):
    title: str = Field(min_length=2, max_length=200, description="待办标题")
    assignee: str = Field(description="负责人或岗位")
    reason: str = Field(default="", description="为什么需要这条待办")
    priority: str = Field(default="medium", description="high / medium / low")


class UpdateExpectedDateParams(BaseModel):
    order_no: str = Field(description="订单号")
    new_expected_date: str = Field(description="新的预计送达日期 ISO 格式，如 2026-12-15")
    reason: str = Field(default="", description="调整依据")


class CompensateOrderParams(BaseModel):
    order_no: str = Field(description="订单号")
    amount: float = Field(gt=0, description="赔付金额（元）")
    reason: str = Field(min_length=2, description="赔付依据")


# ============================================================
# L0 只读工具：自动放行，不改任何状态
# ============================================================
def _q_query_order(ctx: ToolContext, p: QueryOrderParams) -> ToolResult:
    db = ctx.db
    order = db.query(Order).filter(Order.order_no == p.order_no).first()
    if order is None:
        # 明确返回「不存在」，而不是编造一个订单
        return ToolResult(
            ok=False,
            data={"exists": False, "order_no": p.order_no},
            message=f"订单不存在: {p.order_no}",
        )
    today = date.today()
    days_overdue = 0
    logs = []
    for l in order.logistics:
        logs.append(
            {
                "tracking_status": l.tracking_status,
                "expected_date": l.expected_date.isoformat() if l.expected_date else "",
                "location": l.location,
            }
        )
        if l.expected_date and l.expected_date < today and order.status != "delivered":
            days_overdue = max(days_overdue, (today - l.expected_date).days)
    tickets = [
        {"id": t.id, "reason": t.reason, "status": t.status, "severity": t.severity}
        for t in order.tickets
    ]
    return ToolResult(
        data={
            "exists": True,
            "order_no": order.order_no,
            "product_id": order.product_id,
            "amount": order.amount,
            "status": order.status,
            "logistics": logs,
            "open_tickets": [t for t in tickets if t["status"] == "open"],
            "ticket_count": len(tickets),
            "days_overdue": days_overdue,
        }
    )


def _q_query_inventory(ctx: ToolContext, p: QueryInventoryParams) -> ToolResult:
    q = ctx.db.query(Inventory)
    if p.product_id:
        q = q.filter(Inventory.product_id == p.product_id)
    rows = [
        {
            "product_id": i.product_id,
            "product_name": i.product_name,
            "quantity": i.quantity,
            "safety_stock": i.safety_stock,
            "gap": i.safety_stock - i.quantity,
            "is_low": i.quantity < i.safety_stock,
        }
        for i in q.all()
    ]
    return ToolResult(
        data={"items": rows, "low_stock": [r for r in rows if r["is_low"]], "total": len(rows)}
    )


def _q_query_finance(ctx: ToolContext, p: QueryFinanceParams) -> ToolResult:
    from ..services.finance_service import FinanceService

    svc = FinanceService(ctx.db)
    end = date.today()
    start = end - timedelta(days=p.days)
    records = svc.list_records(start, end)
    metrics = svc.calculate_metrics(records)
    return ToolResult(
        data={
            "window_days": p.days,
            "metrics": metrics.model_dump(),
            "category_breakdown": svc.category_breakdown(records),
            "record_count": len(records),
        }
    )


def _q_query_tickets(ctx: ToolContext, p: QueryTicketsParams) -> ToolResult:
    q = ctx.db.query(ExceptionTicket).filter(ExceptionTicket.status == "open")
    if p.order_no:
        order = ctx.db.query(Order).filter(Order.order_no == p.order_no).first()
        if order is None:
            return ToolResult(ok=False, data={"count": 0}, message=f"订单不存在: {p.order_no}")
        q = q.filter(ExceptionTicket.order_id == order.id)
    tickets = q.all()
    return ToolResult(
        data={
            "count": len(tickets),
            "tickets": [
                {
                    "id": t.id,
                    "reason": t.reason,
                    "severity": t.severity,
                    "status": t.status,
                    "assignee": t.assignee,
                }
                for t in tickets
            ],
        }
    )


def _q_query_policy(ctx: ToolContext, p: QueryPolicyParams) -> ToolResult:
    """查经营规程：让 Agent 能解释「我凭什么判定这是异常」。"""
    q = ctx.db.query(BusinessPolicy)
    if p.category:
        q = q.filter(BusinessPolicy.category == p.category)
    rows = q.all()
    return ToolResult(
        data={
            "policies": [
                {
                    "key": r.key,
                    "value": r.value,
                    "value_type": r.value_type,
                    "category": r.category,
                    "description": r.description,
                }
                for r in rows
            ],
            "count": len(rows),
        }
    )


# ============================================================
# L1 可逆写工具：自动执行 + 幂等 + 账本 + 可撤销
# ============================================================
def _w_create_ticket(ctx: ToolContext, p: CreateTicketParams) -> ToolResult:
    """建异常工单。业务层二次去重：同订单同原因未关闭工单不重复建。"""
    db = ctx.db
    order = db.query(Order).filter(Order.order_no == p.order_no).first()
    if order is None:
        return ToolResult(ok=False, message=f"订单不存在: {p.order_no}")

    existing = (
        db.query(ExceptionTicket)
        .filter(
            ExceptionTicket.order_id == order.id,
            ExceptionTicket.reason == p.reason,
            ExceptionTicket.status == "open",
        )
        .first()
    )
    if existing:
        return ToolResult(
            ok=True,
            data={"ticket_id": existing.id, "duplicate": True},
            receipt=f"TICKET-{existing.id}",
            message="工单已存在，幂等跳过",
        )

    ticket = ExceptionTicket(
        order_id=order.id, reason=p.reason, severity=p.severity, assignee=p.assignee
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return ToolResult(
        data={"ticket_id": ticket.id, "duplicate": False},
        receipt=f"TICKET-{ticket.id}",
        message=f"工单已创建: {p.order_no}",
    )


def _w_send_notification(ctx: ToolContext, p: SendNotificationParams) -> ToolResult:
    note = Notification(
        task_no=ctx.task_no,
        channel=p.channel,
        recipient=p.recipient,
        subject=p.subject,
        body=p.body,
        status="sent",
    )
    ctx.db.add(note)
    ctx.db.commit()
    ctx.db.refresh(note)
    return ToolResult(
        data={"notification_id": note.id, "channel": p.channel, "recipient": p.recipient},
        receipt=f"NOTIFY-{note.id}",
        message=f"已通知 {p.recipient}",
    )


def _w_create_todo(ctx: ToolContext, p: CreateTodoParams) -> ToolResult:
    todo = FollowupTask(
        source_task_no=ctx.task_no,
        trigger_ref=ctx.trigger_ref,
        task_type=ctx.task_type,
        title=p.title,
        reason=p.reason,
        assignee=p.assignee,
        priority=p.priority,
        status="open",
    )
    ctx.db.add(todo)
    ctx.db.commit()
    ctx.db.refresh(todo)
    return ToolResult(
        data={"todo_id": todo.id, "assignee": p.assignee},
        receipt=f"TODO-{todo.id}",
        message=f"待办已创建并指派 {p.assignee}",
    )


def _w_update_expected_date(ctx: ToolContext, p: UpdateExpectedDateParams) -> ToolResult:
    order = ctx.db.query(Order).filter(Order.order_no == p.order_no).first()
    if order is None:
        return ToolResult(ok=False, message=f"订单不存在: {p.order_no}")
    try:
        new_date = datetime.strptime(p.new_expected_date, "%Y-%m-%d").date()
    except ValueError:
        return ToolResult(ok=False, message=f"日期格式非法: {p.new_expected_date}")

    old_dates = []
    for l in order.logistics:
        old_dates.append(l.expected_date.isoformat() if l.expected_date else "")
        l.expected_date = new_date
    ctx.db.commit()
    return ToolResult(
        data={
            "order_no": p.order_no,
            "old_expected": old_dates,
            "new_expected": new_date.isoformat(),
        },
        receipt=f"DATE-{p.order_no}",
        message=f"预计送达日期已调整为 {new_date.isoformat()}",
    )


# ============================================================
# L2 不可逆工具：涉及金额，必须人工确认
# ============================================================
def _x_compensate_order(ctx: ToolContext, p: CompensateOrderParams) -> ToolResult:
    """登记订单赔付。真实场景应为付款，这里只落库不下单——演示闸门，不真花钱。"""
    order = ctx.db.query(Order).filter(Order.order_no == p.order_no).first()
    if order is None:
        return ToolResult(ok=False, message=f"订单不存在: {p.order_no}")
    note = Notification(
        task_no=ctx.task_no,
        channel="internal",
        recipient="财务部",
        subject=f"赔付待处理 {p.order_no}",
        body=f"订单 {p.order_no} 赔付 {p.amount} 元。依据：{p.reason}",
        status="sent",
    )
    ctx.db.add(note)
    ctx.db.commit()
    ctx.db.refresh(note)
    return ToolResult(
        data={"order_no": p.order_no, "amount": p.amount, "notification_id": note.id},
        receipt=f"COMP-{note.id}",
        message=f"赔付已登记：{p.amount} 元",
    )


# ============================================================
# 注册
# ============================================================
def _register_all() -> None:
    specs = [
        ToolSpec(
            name="query_order_detail",
            description="查询单个订单的完整状态：物流轨迹、预计送达、逾期天数、未关闭工单",
            func=_q_query_order,
            risk_level="L0",
            params_model=QueryOrderParams,
        ),
        ToolSpec(
            name="query_inventory",
            description="查询库存与安全库存缺口，可按商品编号过滤",
            func=_q_query_inventory,
            risk_level="L0",
            params_model=QueryInventoryParams,
        ),
        ToolSpec(
            name="query_finance_snapshot",
            description="查询近 N 天财务快照：收入、支出、利润、类别构成",
            func=_q_query_finance,
            risk_level="L0",
            params_model=QueryFinanceParams,
        ),
        ToolSpec(
            name="query_open_tickets",
            description="查询未关闭的异常工单，可按订单号过滤",
            func=_q_query_tickets,
            risk_level="L0",
            params_model=QueryTicketsParams,
        ),
        ToolSpec(
            name="query_policy",
            description="查询经营规程与阈值口径（安全库存、超时判定标准等）",
            func=_q_query_policy,
            risk_level="L0",
            params_model=QueryPolicyParams,
        ),
        ToolSpec(
            name="create_ticket",
            description="为订单创建异常工单，同订单同原因不重复创建",
            func=_w_create_ticket,
            risk_level="L1",
            params_model=CreateTicketParams,
            idempotent=True,
            compensable=True,
        ),
        ToolSpec(
            name="send_notification",
            description="向客户或岗位发送通知，正文须包含事实依据",
            func=_w_send_notification,
            risk_level="L1",
            params_model=SendNotificationParams,
            idempotent=True,
            compensable=True,
        ),
        ToolSpec(
            name="create_todo",
            description="创建待办并指派负责人，用于需要人跟进的事项",
            func=_w_create_todo,
            risk_level="L1",
            params_model=CreateTodoParams,
            idempotent=True,
            compensable=True,
        ),
        ToolSpec(
            name="update_expected_date",
            description="调整订单预计送达日期，需说明调整依据",
            func=_w_update_expected_date,
            risk_level="L1",
            params_model=UpdateExpectedDateParams,
            idempotent=True,
            compensable=False,
        ),
        ToolSpec(
            name="mark_order_compensated",
            description="登记订单赔付，涉及金额，必须人工确认",
            func=_x_compensate_order,
            risk_level="L2",
            params_model=CompensateOrderParams,
            idempotent=True,
            compensable=False,
        ),
    ]
    for s in specs:
        tool_registry.register_spec(s)


_register_all()


# ============================================================
# 幂等反查：工具超时后的「不确定态」处理入口
# ============================================================
def lookup_by_receipt(db: Session, tool_name: str, task_no: str) -> dict[str, Any] | None:
    """按任务号反查该动作是否已产生副作用。

    超时/网络异常时绝不能盲重试——先反查。查到就当成功，查不到才允许重试一次。
    """
    if tool_name in ("send_notification", "mark_order_compensated"):
        row = (
            db.query(Notification)
            .filter(Notification.task_no == task_no)
            .order_by(Notification.id.desc())
            .first()
        )
        if row:
            return {"receipt": f"NOTIFY-{row.id}", "notification_id": row.id}
        return None

    if tool_name == "create_todo":
        row = db.query(FollowupTask).filter(FollowupTask.source_task_no == task_no).first()
        if row:
            return {"receipt": f"TODO-{row.id}", "todo_id": row.id}
        return None

    # create_ticket 无 task_no 字段，靠业务层「同订单同原因未关闭」兜底去重，
    # 无需反查也天然幂等。
    return None