"""健康检查与基础探活接口。"""
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db, engine
from ..models import Base
from ..schemas.common import HealthResponse

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db)):
    """服务健康检查：验证 API、数据库、LLM 配置状态。"""
    try:
        db.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception:  # noqa: BLE001
        db_status = "disconnected"

    return HealthResponse(
        status="ok" if db_status == "connected" else "degraded",
        app=settings.APP_NAME,
        version=settings.APP_VERSION,
        database=db_status,
        llm_provider=settings.LLM_PROVIDER,
    )


@router.get("/tools", tags=["system"])
def list_tools():
    """列出当前注册的 Agent 工具，便于前端和面试展示。"""
    from ..core.tool_registry import tool_registry
    return {"success": True, "data": tool_registry.list_tools()}
