"""物流 Agent：订单/异常分析。异常判定用规则，AI 只解释并推荐处理方案。"""
import time

from sqlalchemy.orm import Session

from ..schemas.business import LogisticsResult
from ..schemas.common import AIAnalysis
from ..services.logistics_service import LogisticsService
from .base_agent import BaseAgent


class LogisticsAgent(BaseAgent):
    agent_name = "logistics"

    def _system_prompt(self) -> str:
        return (
            "你是企业物流分析助手。基于给定的确定性物流数据给出客观分析。\n"
            "要求：\n"
            "- 异常判定已由业务规则完成，你只负责解释风险并推荐处理方案，不要自行判定订单是否超时。\n"
            "- 只引用数据中出现的事实，不编造数字。\n"
            "- 输出严格 JSON，格式：{\"summary\": str, \"risks\": [str], \"suggestions\": [str]}"
        )

    async def analyze(
        self, user_input: str, auto_create_tickets: bool = True
    ) -> LogisticsResult:
        start = time.time()
        service = LogisticsService(self.db)
        try:
            # 1. 规则检测异常
            orders = service.list_orders()
            status_counts = service.status_counts()
            delayed = service.detect_delayed_orders()
            low_stock = service.detect_low_stock()

            tickets_created = 0
            if auto_create_tickets:
                tickets_created = service.auto_create_tickets_for_delays()

            data = {
                "total_orders": len(orders),
                "status_counts": status_counts,
                "delayed_orders": [d.model_dump() for d in delayed],
                "low_stock_products": low_stock,
                "tickets_created": tickets_created,
            }

            # 2. AI 解释
            ai_raw = await self._explain(data, user_input)
            ai = AIAnalysis(**ai_raw)

            self._log(
                user_input, "detect_logistics_anomalies", str({"auto_ticket": auto_create_tickets}),
                data, "success", start,
            )

            return LogisticsResult(
                total_orders=len(orders),
                status_counts=status_counts,
                delayed_orders=delayed,
                low_stock_products=low_stock,
                tickets_created=tickets_created,
                ai_analysis=ai,
            )
        except Exception as exc:  # noqa: BLE001
            self._log(user_input, "detect_logistics_anomalies", "", str(exc), "failed", start, str(exc))
            raise
