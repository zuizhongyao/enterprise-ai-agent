"""运营 API：任务统计、AI 部门日报。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..agents import OperationsAgent
from ..database import get_db
from ..schemas.business import OperationsResult
from ..schemas.common import APIResponse
from ..services.operations_service import OperationsService
from ..services.report_service import ReportService

router = APIRouter(prefix="/api/operations", tags=["operations"])


@router.get("/summary", response_model=APIResponse[dict])
def summary(db: Session = Depends(get_db)):
    return APIResponse(data=OperationsService(db).overall_summary())


@router.get("/departments", response_model=APIResponse[list[dict]])
def departments(db: Session = Depends(get_db)):
    return APIResponse(data=[d.model_dump() for d in OperationsService(db).department_stats()])


@router.post("/analyze", response_model=APIResponse[OperationsResult])
async def analyze(
    question: str = Query("生成今天的运营日报"),
    department: str | None = Query(None),
    save_report: bool = Query(True),
    db: Session = Depends(get_db),
):
    agent = OperationsAgent(db)
    result = await agent.analyze(question, department)
    if save_report:
        ReportService(db).save_structured_report(
            "operations", "运营分析报告", result.model_dump(), agent_name="operations"
        )
    return APIResponse(data=result)
