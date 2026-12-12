"""通用响应与结构化输出 schema。"""
from typing import Any, Generic, TypeVar
from pydantic import BaseModel, Field

T = TypeVar("T")


class APIResponse(BaseModel, Generic[T]):
    """统一 API 响应包装。"""
    success: bool = True
    message: str = "ok"
    data: T | None = None


class AIAnalysis(BaseModel):
    """AI 分析的标准结构化输出（Day 5 目标格式）。"""
    summary: str = Field(description="总体结论")
    risks: list[str] = Field(default_factory=list, description="识别到的风险")
    suggestions: list[str] = Field(default_factory=list, description="改进建议")


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    database: str
    llm_provider: str
