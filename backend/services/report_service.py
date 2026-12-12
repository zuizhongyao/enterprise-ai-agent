"""报告服务：结构化报告的持久化与查询。"""
import json
from typing import Any

from sqlalchemy.orm import Session

from ..models import Report, AgentLog


class ReportService:
    def __init__(self, db: Session):
        self.db = db

    def save_report(
        self, report_type: str, title: str, content: str, agent_name: str = ""
    ) -> Report:
        report = Report(
            type=report_type, title=title, content=content, agent_name=agent_name
        )
        self.db.add(report)
        self.db.commit()
        self.db.refresh(report)
        return report

    def save_structured_report(
        self, report_type: str, title: str, data: dict[str, Any], agent_name: str = ""
    ) -> Report:
        """保存结构化报告（dict 转 JSON 字符串）。"""
        return self.save_report(
            report_type, title, json.dumps(data, ensure_ascii=False, default=str), agent_name
        )

    def list_reports(self, report_type: str | None = None, limit: int = 50) -> list[Report]:
        q = self.db.query(Report)
        if report_type:
            q = q.filter(Report.type == report_type)
        return q.order_by(Report.created_at.desc()).limit(limit).all()

    def get_report(self, report_id: int) -> Report | None:
        return self.db.query(Report).filter(Report.id == report_id).first()


class AgentLogService:
    """Agent 执行记录：面试时展示 Agent 完整执行过程。"""

    def __init__(self, db: Session):
        self.db = db

    def log(
        self,
        agent_name: str,
        user_input: str,
        tool_name: str = "",
        tool_arguments: str = "",
        tool_result: str = "",
        execution_status: str = "success",
        execution_time: float = 0.0,
        error_message: str = "",
    ) -> AgentLog:
        entry = AgentLog(
            agent_name=agent_name,
            user_input=user_input,
            tool_name=tool_name,
            tool_arguments=tool_arguments,
            tool_result=tool_result,
            execution_status=execution_status,
            execution_time=execution_time,
            error_message=error_message,
        )
        self.db.add(entry)
        self.db.commit()
        return entry

    def list_logs(self, agent_name: str | None = None, limit: int = 100) -> list[AgentLog]:
        q = self.db.query(AgentLog)
        if agent_name:
            q = q.filter(AgentLog.agent_name == agent_name)
        return q.order_by(AgentLog.created_at.desc()).limit(limit).all()
