"""总控 Agent 的结构化契约。"""
from typing import Any
from pydantic import BaseModel, Field

from .common import AIAnalysis
from .business import FinanceResult, LogisticsResult, OperationsResult


class ManagerPlan(BaseModel):
    """总控 Agent 的任务规划结果。"""
    intent: str = Field(description="识别出的意图")
    agents_to_call: list[str] = Field(default_factory=list, description="需要调用的业务 Agent")
    reasoning: str = Field(default="", description="规划依据")


class ComprehensiveReport(BaseModel):
    """综合经营分析报告。"""
    question: str
    plan: ManagerPlan
    finance: FinanceResult | None = None
    logistics: LogisticsResult | None = None
    operations: OperationsResult | None = None
    ai_summary: AIAnalysis
    top_issues: list[str] = Field(default_factory=list, description="最需要解决的三个问题")
    raw_data: dict[str, Any] = Field(default_factory=dict)
