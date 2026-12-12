"""Agent 基类：统一 LLM 调用、执行日志、错误处理。

playbook 铁律落地：
- 业务计算走 Service 层，Agent 只做理解/规划/解释。
- 每次执行记录到 agent_logs，可观测、可在面试展示。
"""
import time
from typing import Any

from sqlalchemy.orm import Session

from ..core.llm_service import LLMService
from ..services.report_service import AgentLogService


class BaseAgent:
    agent_name = "base"

    def __init__(self, db: Session, llm: LLMService | None = None):
        self.db = db
        self.llm = llm or LLMService()
        self.log_service = AgentLogService(db)

    def _system_prompt(self) -> str:
        raise NotImplementedError

    def _log(
        self,
        user_input: str,
        tool_name: str,
        tool_arguments: str,
        tool_result: Any,
        status: str,
        start: float,
        error: str = "",
    ) -> None:
        """统一记录执行过程，失败不抛出以免影响主流程。"""
        try:
            self.log_service.log(
                agent_name=self.agent_name,
                user_input=user_input,
                tool_name=tool_name,
                tool_arguments=tool_arguments,
                tool_result=str(tool_result)[:2000],
                execution_status=status,
                execution_time=round(time.time() - start, 3),
                error_message=error,
            )
        except Exception:  # noqa: BLE001
            pass

    async def _explain(self, data: dict[str, Any], user_input: str) -> dict:
        """把确定性计算结果交给 AI 解释，返回结构化 JSON。"""
        system_prompt = self._system_prompt()
        user_prompt = (
            f"用户问题：{user_input}\n\n"
            f"以下是系统计算出的确定性业务数据（单位：元）：\n{data}\n\n"
            "请基于这些数据给出分析，严格返回 JSON（summary/risks/suggestions 三个字段）。"
            "不要编造数据中不存在的数字。"
        )
        return await self.llm.generate_json(system_prompt, user_prompt)
