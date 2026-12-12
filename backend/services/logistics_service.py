"""物流服务：订单/库存查询、异常检测（纯规则）、工单创建（幂等去重）。

playbook 铁律：异常识别由 Python 业务规则完成，AI 不自行判定业务事实。
"""
from datetime import date
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import Order, Logistics, Inventory, ExceptionTicket
from ..schemas.business import DelayedOrder


class LogisticsService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 数据访问 ----------
    def list_orders(self, limit: int = 1000) -> list[Order]:
        return self.db.query(Order).order_by(Order.created_at.desc()).limit(limit).all()

    def get_order(self, order_no: str) -> Order | None:
        return self.db.query(Order).filter(Order.order_no == order_no).first()

    def get_inventory(self) -> list[Inventory]:
        return self.db.query(Inventory).all()

    # ---------- 异常检测（确定性规则） ----------
    def status_counts(self) -> dict[str, int]:
        rows = self.db.query(Order.status, func.count(Order.id)).group_by(Order.status).all()
        return {status: count for status, count in rows}

    def detect_delayed_orders(self, today: date | None = None) -> list[DelayedOrder]:
        """判定延迟：状态为 delayed，或有物流记录 expected_date 早于今天且未送达。"""
        today = today or date.today()
        delayed: list[DelayedOrder] = []
        for order in self.list_orders():
            is_delayed = order.status == "delayed"
            expected = ""
            days_over = 0
            for log in order.logistics:
                if log.expected_date:
                    expected = log.expected_date.isoformat()
                    if log.expected_date < today and order.status != "delivered":
                        is_delayed = True
                        days_over = max(days_over, (today - log.expected_date).days)
            if is_delayed:
                delayed.append(
                    DelayedOrder(
                        order_no=order.order_no,
                        status=order.status,
                        expected_date=expected,
                        days_overdue=days_over,
                    )
                )
        return delayed

    def detect_low_stock(self) -> list[dict[str, Any]]:
        """库存低于安全库存视为风险。"""
        result = []
        for item in self.get_inventory():
            if item.quantity < item.safety_stock:
                result.append(
                    {
                        "product_id": item.product_id,
                        "product_name": item.product_name,
                        "quantity": item.quantity,
                        "safety_stock": item.safety_stock,
                        "gap": item.safety_stock - item.quantity,
                    }
                )
        return result

    # ---------- 工单创建（幂等去重） ----------
    def create_exception_ticket(
        self, order_no: str, reason: str, severity: str = "medium", assignee: str = ""
    ) -> tuple[bool, str]:
        """创建异常工单。若该订单已有相同原因的 open 工单则跳过，避免重复预警。"""
        order = self.get_order(order_no)
        if order is None:
            return False, f"订单不存在: {order_no}"

        existing = (
            self.db.query(ExceptionTicket)
            .filter(
                ExceptionTicket.order_id == order.id,
                ExceptionTicket.reason == reason,
                ExceptionTicket.status == "open",
            )
            .first()
        )
        if existing:
            return False, f"工单已存在，跳过（幂等）: {order_no}"

        # 敏感操作审批检查（记录审批日志）
        from ..core.security import check_approval
        check_approval("create_exception_ticket", f"{order_no} | {reason}")

        ticket = ExceptionTicket(
            order_id=order.id, reason=reason, severity=severity, assignee=assignee
        )
        self.db.add(ticket)
        self.db.commit()
        return True, f"工单已创建: {order_no}"

    def auto_create_tickets_for_delays(self) -> int:
        """为所有延迟订单自动创建工单（去重），返回新创建数量。"""
        created = 0
        for delayed in self.detect_delayed_orders():
            ok, _ = self.create_exception_ticket(
                order_no=delayed.order_no,
                reason="物流超时，超过预计送达日期",
                severity="high",
                assignee="物流部",
            )
            if ok:
                created += 1
        return created
