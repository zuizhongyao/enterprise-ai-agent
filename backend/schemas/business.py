"""业务 Agent 的结构化输出契约（playbook 铁律：用 Pydantic 约束 Agent 输入输出）。"""
from typing import Any
from pydantic import BaseModel, Field

from .common import AIAnalysis


# ---------- 财务 Agent ----------
class FinanceMetrics(BaseModel):
    revenue: float = Field(description="收入")
    expense: float = Field(description="支出")
    profit: float = Field(description="利润")
    record_count: int = Field(default=0, description="参与计算的记录数")


class FinanceResult(BaseModel):
    metrics: FinanceMetrics
    category_breakdown: dict[str, float] = Field(default_factory=dict)
    ai_analysis: AIAnalysis


# ---------- 物流 Agent ----------
class DelayedOrder(BaseModel):
    order_no: str
    status: str
    expected_date: str = ""
    days_overdue: int = 0


class LogisticsResult(BaseModel):
    total_orders: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)
    delayed_orders: list[DelayedOrder] = Field(default_factory=list)
    low_stock_products: list[dict[str, Any]] = Field(default_factory=list)
    tickets_created: int = 0
    ai_analysis: AIAnalysis


# ---------- 运营 Agent ----------
class DepartmentStats(BaseModel):
    department: str
    total: int = 0
    completed: int = 0
    overdue: int = 0
    completion_rate: float = 0.0


class OperationsResult(BaseModel):
    total_tasks: int = 0
    completed_tasks: int = 0
    overdue_tasks: int = 0
    completion_rate: float = 0.0
    departments: list[DepartmentStats] = Field(default_factory=list)
    ai_analysis: AIAnalysis
