"""Agent 可观测性模型：执行日志、报告。"""
from datetime import datetime
from sqlalchemy import String, Integer, DateTime, Text, Float
from sqlalchemy.orm import Mapped, mapped_column
from ..database import Base


class AgentLog(Base):
    """Agent 执行记录表：面试时用于展示 Agent 的完整执行过程。"""
    __tablename__ = "agent_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    agent_name: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    user_input: Mapped[str] = mapped_column(Text, default="")
    tool_name: Mapped[str] = mapped_column(String(100), default="")
    tool_arguments: Mapped[str] = mapped_column(Text, default="")
    tool_result: Mapped[str] = mapped_column(Text, default="")
    execution_status: Mapped[str] = mapped_column(String(20), default="success")
    execution_time: Mapped[float] = mapped_column(Float, default=0.0, comment="秒")
    error_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    agent_name: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
