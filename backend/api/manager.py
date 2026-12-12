"""总控 Agent API：综合经营分析。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..agents import ManagerAgent
from ..database import get_db
from ..schemas.common import APIResponse
from ..schemas.manager import ComprehensiveReport

router = APIRouter(prefix="/api/manager", tags=["manager"])


@router.post("/analyze", response_model=APIResponse[ComprehensiveReport])
async def analyze(
    question: str = Query(
        "请分析本月企业经营情况，结合财务、物流、运营三个模块，找出最需要解决的三个问题并给出建议"
    ),
    save_report: bool = Query(True),
    db: Session = Depends(get_db),
):
    """总控 Agent：意图识别 → 路由业务 Agent → 汇总综合报告。"""
    agent = ManagerAgent(db)
    result = await agent.run(question, save_report=save_report)
    return APIResponse(data=result)
