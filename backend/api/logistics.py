"""物流 API：订单、异常检测、AI 分析、工单。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..agents import LogisticsAgent
from ..database import get_db
from ..schemas.business import LogisticsResult
from ..schemas.common import APIResponse
from ..services.logistics_service import LogisticsService
from ..services.report_service import ReportService

router = APIRouter(prefix="/api/logistics", tags=["logistics"])


@router.get("/orders", response_model=APIResponse[list[dict]])
def list_orders(db: Session = Depends(get_db)):
    orders = LogisticsService(db).list_orders()
    data = [
        {
            "order_no": o.order_no, "product_id": o.product_id,
            "amount": o.amount, "status": o.status,
            "logistics": [
                {"tracking_status": l.tracking_status, "expected_date": str(l.expected_date)}
                for l in o.logistics
            ],
        }
        for o in orders
    ]
    return APIResponse(data=data)


@router.get("/delayed", response_model=APIResponse[list[dict]])
def delayed(db: Session = Depends(get_db)):
    return APIResponse(data=[d.model_dump() for d in LogisticsService(db).detect_delayed_orders()])


@router.get("/low-stock", response_model=APIResponse[list[dict]])
def low_stock(db: Session = Depends(get_db)):
    return APIResponse(data=LogisticsService(db).detect_low_stock())


@router.post("/analyze", response_model=APIResponse[LogisticsResult])
async def analyze(
    question: str = Query("分析一下物流情况"),
    auto_create_tickets: bool = Query(True),
    save_report: bool = Query(True),
    db: Session = Depends(get_db),
):
    agent = LogisticsAgent(db)
    result = await agent.analyze(question, auto_create_tickets)
    if save_report:
        ReportService(db).save_structured_report(
            "logistics", "物流异常分析报告", result.model_dump(), agent_name="logistics"
        )
    return APIResponse(data=result)
