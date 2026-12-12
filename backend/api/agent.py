"""Agent 可观测性 API：执行日志与报告历史（面试展示执行过程用）。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas.common import APIResponse
from ..services.report_service import AgentLogService, ReportService

router = APIRouter(prefix="/api", tags=["observability"])


@router.get("/agent-logs", response_model=APIResponse[list[dict]])
def agent_logs(
    agent_name: str | None = Query(None),
    limit: int = Query(100),
    db: Session = Depends(get_db),
):
    logs = AgentLogService(db).list_logs(agent_name, limit)
    data = [
        {
            "id": l.id, "agent_name": l.agent_name, "user_input": l.user_input,
            "tool_name": l.tool_name, "tool_arguments": l.tool_arguments,
            "tool_result": l.tool_result[:300], "execution_status": l.execution_status,
            "execution_time": l.execution_time, "error_message": l.error_message,
            "created_at": str(l.created_at),
        }
        for l in logs
    ]
    return APIResponse(data=data)


@router.get("/reports", response_model=APIResponse[list[dict]])
def reports(
    report_type: str | None = Query(None),
    limit: int = Query(50),
    db: Session = Depends(get_db),
):
    items = ReportService(db).list_reports(report_type, limit)
    data = [
        {
            "id": r.id, "type": r.type, "title": r.title,
            "content": r.content[:500], "agent_name": r.agent_name,
            "created_at": str(r.created_at),
        }
        for r in items
    ]
    return APIResponse(data=data)


@router.get("/reports/{report_id}", response_model=APIResponse[dict])
def report_detail(report_id: int, db: Session = Depends(get_db)):
    r = ReportService(db).get_report(report_id)
    if not r:
        return APIResponse(success=False, message="报告不存在", data=None)
    return APIResponse(data={
        "id": r.id, "type": r.type, "title": r.title,
        "content": r.content, "agent_name": r.agent_name, "created_at": str(r.created_at),
    })
