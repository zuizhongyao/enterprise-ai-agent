"""运营 Agent：任务统计、延期分析、部门日报生成。"""
import time

from sqlalchemy.orm import Session

from ..schemas.business import OperationsResult
from ..schemas.common import AIAnalysis
from ..services.operations_service import OperationsService
from .base_agent import BaseAgent


class OperationsAgent(BaseAgent):
    agent_name = "operations"

    def _system_prompt(self) -> str:
        return (
            "你是企业运营分析助手。基于给定的确定性任务统计数据给出客观分析。\n"
            "要求：\n"
            "- 统计已完成，你只负责生成部门日报式解读，不编造数字。\n"
            "- 关注完成率低的部门和延期任务，给出可落地建议。\n"
            "- 输出严格 JSON，格式：{\"summary\": str, \"risks\": [str], \"suggestions\": [str]}"
        )

    async def analyze(self, user_input: str, department: str | None = None) -> OperationsResult:
        start = time.time()
        service = OperationsService(self.db)
        try:
            # 1. 规则统计
            summary = service.overall_summary()
            dept_stats = service.department_stats()
            if department:
                dept_stats = [d for d in dept_stats if d.department == department]

            data = {
                **summary,
                "departments": [d.model_dump() for d in dept_stats],
                "filter_department": department or "全部",
            }

            # 2. AI 解释
            ai_raw = await self._explain(data, user_input)
            ai = AIAnalysis(**ai_raw)

            self._log(
                user_input, "get_task_statistics", str({"department": department}),
                data, "success", start,
            )

            return OperationsResult(
                total_tasks=summary["total_tasks"],
                completed_tasks=summary["completed_tasks"],
                overdue_tasks=summary["overdue_tasks"],
                completion_rate=summary["completion_rate"],
                departments=dept_stats,
                ai_analysis=ai,
            )
        except Exception as exc:  # noqa: BLE001
            self._log(user_input, "get_task_statistics", "", str(exc), "failed", start, str(exc))
            raise
