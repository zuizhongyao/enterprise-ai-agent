"""财务 Agent：理解财务问题 → 调用财务工具 → AI 解释 → 结构化报告。"""
import time
from datetime import date

from sqlalchemy.orm import Session

from ..schemas.business import FinanceResult, FinanceMetrics
from ..schemas.common import AIAnalysis
from ..services.finance_service import FinanceService
from .base_agent import BaseAgent


class FinanceAgent(BaseAgent):
    agent_name = "finance"

    def _system_prompt(self) -> str:
        return (
            "你是企业财务分析助手。基于给定的确定性财务数据给出客观分析。\n"
            "要求：\n"
            "- 只引用数据中出现的事实，不编造数字。\n"
            "- 输出严格 JSON，格式：{\"summary\": str, \"risks\": [str], \"suggestions\": [str]}\n"
            "- 语言简洁专业，面向管理者。"
        )

    async def analyze(
        self, user_input: str, start_date: date | None = None, end_date: date | None = None
    ) -> FinanceResult:
        start = time.time()
        service = FinanceService(self.db)
        try:
            # 1. 调用财务工具（确定性计算）
            records = service.list_records(start_date, end_date)
            metrics = service.calculate_metrics(records)
            breakdown = service.category_breakdown(records)

            data = {
                "metrics": metrics.model_dump(),
                "category_breakdown": breakdown,
            }

            # 2. AI 只负责解释
            ai_raw = await self._explain(data, user_input)
            ai = AIAnalysis(**ai_raw)

            # 3. 记录成功执行
            self._log(
                user_input, "get_financial_metrics", str({"start": str(start_date), "end": str(end_date)}),
                data, "success", start,
            )

            return FinanceResult(metrics=metrics, category_breakdown=breakdown, ai_analysis=ai)
        except Exception as exc:  # noqa: BLE001
            self._log(user_input, "get_financial_metrics", "", str(exc), "failed", start, str(exc))
            raise
