"""执行账本模型：任务（execution_tasks）、步级审计（execution_steps）、熔断状态（task_type_state）。

与 agent_logs 的分工：
- agent_logs 回答「谁在什么时候调了什么」，是技术日志，一次调用一条，写完即终。
- execution_tasks 回答「这件事办成了吗」，是业务账本，跨小时/跨天，有状态迁移、幂等键、外部回执、补偿与核销。
两者不合并、不替换。
"""
from datetime import datetime

from sqlalchemy import String, Integer, DateTime, Text, Float, Index
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class ExecutionTask(Base):
    """一次经营任务执行的完整账本记录。"""

    __tablename__ = "execution_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    task_no: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    task_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)

    # ---------- 触发信息 ----------
    trigger_source: Mapped[str] = mapped_column(String(30), default="manual", comment="n8n / webhook / manual")
    trigger_payload: Mapped[str] = mapped_column(Text, default="", comment="JSON：触发时的业务对象快照")
    trigger_ref: Mapped[str] = mapped_column(String(100), default="", index=True, comment="业务主键，如订单号")

    # ---------- 决策信息 ----------
    evidence: Mapped[str] = mapped_column(Text, default="", comment="JSON：决策依据（确定性计算结果）")
    decided_action: Mapped[str] = mapped_column(String(80), default="")
    action_params: Mapped[str] = mapped_column(Text, default="", comment="JSON：动作实参")
    risk_level: Mapped[str] = mapped_column(String(4), default="L1", comment="L0/L1/L2，服务端以 ToolSpec 为准")
    model_risk_level: Mapped[str] = mapped_column(
        String(4), default="", comment="模型自报的风险等级，仅用于对照告警，不参与执行"
    )
    rationale: Mapped[str] = mapped_column(Text, default="", comment="AI 决策理由，审计用")

    # ---------- 执行结果 ----------
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending_decision", index=True)
    external_receipt: Mapped[str] = mapped_column(Text, default="", comment="JSON：外部系统返回（工单号等）")
    compensation: Mapped[str] = mapped_column(Text, default="", comment="JSON：补偿动作与结果")
    reconcile_result: Mapped[str] = mapped_column(Text, default="", comment="JSON：核销时回查到的实际业务状态")
    error_message: Mapped[str] = mapped_column(Text, default="")

    # ---------- 时间与责任 ----------
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(30), default="agent")
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approve_deadline: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("ix_exec_task_type_status", "task_type", "status"),
        Index("ix_exec_ref_type", "trigger_ref", "task_type"),
    )


class ExecutionStep(Base):
    """任务内的单步审计：回答「到底哪一步出了问题」。"""

    __tablename__ = "execution_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    task_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    step_no: Mapped[int] = mapped_column(Integer, default=1)
    step_type: Mapped[str] = mapped_column(
        String(20), default="query", comment="query/decide/execute/compensate/reconcile"
    )
    tool_name: Mapped[str] = mapped_column(String(80), default="")
    tool_args: Mapped[str] = mapped_column(Text, default="")
    tool_result: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(
        String(20), default="success", comment="success/failed/skipped/unknown"
    )
    error_message: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class TaskTypeState(Base):
    """任务类型健康状态：熔断计数。防止外部系统故障时疯狂重试。"""

    __tablename__ = "task_type_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    task_type: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    total_runs: Mapped[int] = mapped_column(Integer, default=0)
    total_failures: Mapped[int] = mapped_column(Integer, default=0)
    circuit_open_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class Notification(Base):
    """本地通知表：承接所有「对外发送」动作。

    设计取舍：不真发短信/邮件/IM。执行型演示的关键是「动作有没有落地、能不能核销」，
    而不是真的打扰到人。所有对外动作写这张表，可查、可核销、可撤销，零外部依赖。
    """

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    task_no: Mapped[str] = mapped_column(String(50), default="", index=True)
    channel: Mapped[str] = mapped_column(String(30), default="internal", comment="internal/email/sms/im")
    recipient: Mapped[str] = mapped_column(String(100), default="")
    subject: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="sent", comment="sent/revoked")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class FollowupTask(Base):
    """跟进任务：核销失败或需人工接手时的落点。

    与 execution_tasks 的区别：execution_tasks 是「AI 做了什么」，
    followup_tasks 是「接下来该人做什么」。核销 reconciled_bad 只生成跟进任务，
    不自动重试原动作——因为问题没解决时重复执行通常无效且会放大污染。
    """

    __tablename__ = "followup_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_task_no: Mapped[str] = mapped_column(String(50), default="", index=True)
    task_type: Mapped[str] = mapped_column(String(50), default="")
    trigger_ref: Mapped[str] = mapped_column(String(100), default="", index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    assignee: Mapped[str] = mapped_column(String(50), default="")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open", comment="open/closed")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class BusinessPolicy(Base):
    """经营规程：阈值口径的单一来源（安全库存、超时天数、审批金额线）。

    为什么建表而不是写死在代码里：执行型 Agent 必须能「查规程」，
    才能解释自己为什么判定为异常。写死在 if 里的阈值，Agent 看不见、也质疑不了。
    """

    __tablename__ = "business_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    value: Mapped[str] = mapped_column(String(200), default="")
    value_type: Mapped[str] = mapped_column(String(20), default="str", comment="int/float/str/bool")
    category: Mapped[str] = mapped_column(String(50), default="general", index=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)