"""财务 API：数据查询、Excel 上传、AI 分析、报告历史。"""
from datetime import date

from fastapi import APIRouter, Depends, File, UploadFile, Query
from sqlalchemy.orm import Session

from ..agents import FinanceAgent
from ..database import get_db
from ..schemas.business import FinanceResult
from ..schemas.common import APIResponse
from ..services.finance_service import FinanceService
from ..services.report_service import ReportService

router = APIRouter(prefix="/api/finance", tags=["finance"])


@router.get("/records", response_model=APIResponse[list[dict]])
def list_records(
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    db: Session = Depends(get_db),
):
    records = FinanceService(db).list_records(start_date, end_date)
    data = [
        {
            "id": r.id, "date": str(r.date), "category": r.category,
            "amount": r.amount, "type": r.type, "description": r.description,
        }
        for r in records
    ]
    return APIResponse(data=data)


@router.post("/upload", response_model=APIResponse[dict])
async def upload_excel(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """上传 Excel → Pandas 解析清洗 → 入库。"""
    content = await file.read()
    records, errors = FinanceService.parse_excel(content)
    if not records:
        return APIResponse(success=False, message="未解析出有效数据", data={"errors": errors})
    count = FinanceService(db).add_records(records, source_file=file.filename or "")
    return APIResponse(
        message=f"成功入库 {count} 条，跳过 {len(errors)} 条",
        data={"imported": count, "errors": errors[:20]},
    )


@router.post("/analyze", response_model=APIResponse[FinanceResult])
async def analyze(
    question: str = Query("分析一下本月财务情况"),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    save_report: bool = Query(True),
    db: Session = Depends(get_db),
):
    """财务 Agent 分析：调用工具 → AI 解释 → 结构化结果 → 可选入库。"""
    agent = FinanceAgent(db)
    result = await agent.analyze(question, start_date, end_date)
    if save_report:
        ReportService(db).save_structured_report(
            "finance", "财务分析报告", result.model_dump(), agent_name="finance"
        )
    return APIResponse(data=result)


@router.get("/trend", response_model=APIResponse[list[dict]])
def trend(db: Session = Depends(get_db)):
    return APIResponse(data=FinanceService(db).monthly_trend())
