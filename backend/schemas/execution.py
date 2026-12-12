"""执行链路的结构化契约。"""
from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------- 触发 ----------
class TriggerRequest(BaseModel):
    """事件触发入参。故意不接收自由文本——让模型解析自然语言等于把不确定性前移。"""

    task_type: str = Field(description="任务类型，见 /api/execution/task-types")
    trigger_ref: str = Field(description="业务主键：订单号 / 商品编号 / 任务ID")
    source: str = Field(default="manual", description="n8n / webhook / manual")
    payload: dict[str, Any] = Field(default_factory=dict, description="触发时的业务对象快照")
    auto_execute: bool = Field(
        default=True, description="是否立即决策；false 则只登记任务不决策"
    )


# ---------- 决策（模型输出契约） ----------
class ActionDecision(BaseModel):
    """模型选出的动作。字段全部强约束，避免自由文本。"""

    action: str = Field(description="必须来自任务目录的 allowed_actions")
    params: dict[str, Any] = Field(default_factory=dict, description="工具实参")
    risk_level: Literal["L0", "L1", "L2"] = Field(default="L1", description="模型自报等级")
    rationale: str = Field(default="", description="决策理由，审计用")
    evidence_refs: list[str] = Field(default_factory=list, description="引用了哪些证据字段")
    confidence: float = Field(default=0.5, ge=0, le=1)


class NoAction(BaseModel):
    """明确表示「不需要动作」——执行型系统的安全阀。"""

    reason: str = Field(description="为什么不需要动作")
    missing_evidence: list[str] = Field(default_factory=list, description="缺哪些证据")


class DecisionResult(BaseModel):
    """决策层最终产出（含校验结果）。"""

    kind: Literal["action", "no_action", "rejected"] = "action"
    action: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = "L1"
    model_risk_level: str = ""
    rationale: str = ""
    rejection_reason: str = ""
    confidence: float = 0.0
    provider: str = ""


# ---------- 账本对外结构 ----------
class ExecutionStepOut(BaseModel):
    step_no: int = 0
    step_type: str = ""
    tool_name: str = ""
    tool_args: str = ""
    tool_result: str = ""
    status: str = ""
    error_message: str = ""
    duration_ms: int = 0
    created_at: str = ""


class ExecutionTaskOut(BaseModel):
    task_no: str
    task_type: str
    task_type_name: str = ""
    trigger_source: str = ""
    trigger_ref: str = ""
    status: str = ""
    decided_action: str = ""
    action_params: str = ""
    risk_level: str = ""
    rationale: str = ""
    external_receipt: str = ""
    reconcile_result: str = ""
    compensation: str = ""
    error_message: str = ""
    approved_by: str = ""
    approve_deadline: str = ""
    executed_at: str = ""
    reconciled_at: str = ""
    created_at: str = ""
    evidence: str = ""
    steps: list[ExecutionStepOut] = Field(default_factory=list)


class TriggerResponse(BaseModel):
    task_no: str
    status: str
    task_type: str
    decided_action: str = ""
    risk_level: str = ""
    duplicate: bool = False
    message: str = ""
    needs_approval: bool = False
    receipt: str = ""      # 外部回执单号（成功时返回，便于前端/调用方直接引用）


class PendingItem(BaseModel):
    task_no: str
    task_type: str
    trigger_ref: str
    decided_action: str
    risk_level: str
    rationale: str
    evidence: str
    approve_deadline: str
    created_at: str


class HealthOut(BaseModel):
    task_type: str
    total_runs: int
    total_failures: int
    consecutive_failures: int
    circuit_open: bool
    circuit_open_until: str = ""