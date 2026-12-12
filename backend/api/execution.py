"""执行链路 API：事件触发、账本查询、人工审批、核销、健康度。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agents.execution_orchestrator import ExecutionOrchestrator
from ..config import settings
from ..core.logging_config import logger
from ..core.task_catalog import list_task_types
from ..database import get_db
from ..schemas.common import APIResponse
from ..schemas.execution import (
    ExecutionStepOut,
    ExecutionTaskOut,
    HealthOut,
    PendingItem,
    TriggerRequest,
    TriggerResponse,
)
from ..services.execution_service import (
    STATUS_AWAITING_APPROVAL,
    ExecutionService,
)
from ..services.reconcile_service import ReconcileService

router = APIRouter(prefix="/api/execution", tags=["execution"])


def _ensure_enabled() -> None:
    if not settings.EXECUTION_ENABLED:
        raise HTTPException(status_code=503, detail="执行链路已关闭（EXECUTION_ENABLED=false）")


def _task_out(task, execution: ExecutionService) -> ExecutionTaskOut:
    from ..core.task_catalog import get_task_definition

    task_def = get_task_definition(task.task_type)
    steps = execution.steps(task)
    return ExecutionTaskOut(
        task_no=task.task_no,
        task_type=task.task_type,
        task_type_name=task_def.display_name if task_def else task.task_type,
        trigger_source=task.trigger_source,
        trigger_ref=task.trigger_ref,
        status=task.status,
        decided_action=task.decided_action,
        action_params=task.action_params,
        risk_level=task.risk_level,
        rationale=task.rationale,
        external_receipt=task.external_receipt,
        reconcile_result=task.reconcile_result,
        compensation=task.compensation,
        error_message=task.error_message,
        approved_by=task.approved_by,
        approve_deadline=str(task.approve_deadline or ""),
        executed_at=str(task.executed_at or ""),
        reconciled_at=str(task.reconciled_at or ""),
        created_at=str(task.created_at),
        evidence=task.evidence,
        steps=[
            ExecutionStepOut(
                step_no=s.step_no,
                step_type=s.step_type,
                tool_name=s.tool_name,
                tool_args=s.tool_args,
                tool_result=s.tool_result,
                status=s.status,
                error_message=s.error_message,
                duration_ms=s.duration_ms,
                created_at=str(s.created_at),
            )
            for s in steps
        ],
    )


@router.get("/task-types", response_model=APIResponse[list[dict]])
def task_types():
    """列出可用任务类型与允许动作（AI 的可行动边界）。"""
    return APIResponse(data=list_task_types())


@router.get("/capabilities", response_model=APIResponse[dict])
def capabilities():
    """完整能力自描述：任务目录 + 工具规格 + 闸门定义。"""
    return APIResponse(data=ExecutionOrchestrator.describe_capabilities())


@router.post("/trigger", response_model=APIResponse[TriggerResponse])
async def trigger(payload: TriggerRequest, db: Session = Depends(get_db)):
    """事件触发：识别任务 → AI 决策 → 闸门 → 执行 → 归档。"""
    _ensure_enabled()
    orch = ExecutionOrchestrator(db)
    try:
        result = await orch.trigger(
            task_type=payload.task_type,
            trigger_ref=payload.trigger_ref,
            source=payload.source,
            payload=payload.payload,
            auto_execute=payload.auto_execute,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return APIResponse(data=result)


@router.post("/scan", response_model=APIResponse[list[TriggerResponse]])
async def scan(
    task_types: str | None = Query(None, description="逗号分隔，留空则全扫"),
    db: Session = Depends(get_db),
):
    """自动巡检：扫描业务库发现待处理事件（n8n 定时调用）。"""
    _ensure_enabled()
    orch = ExecutionOrchestrator(db)
    types = [t.strip() for t in task_types.split(",")] if task_types else None
    results = await orch.scan(types)
    return APIResponse(data=results, message=f"巡检完成，产生 {len(results)} 个任务")


@router.get("/tasks", response_model=APIResponse[list[ExecutionTaskOut]])
def list_tasks(
    status: str | None = Query(None),
    task_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    execution = ExecutionService(db)
    rows = execution.list_tasks(status=status, task_type=task_type, limit=limit)
    return APIResponse(data=[_task_out(t, execution) for t in rows])


@router.get("/tasks/{task_no}", response_model=APIResponse[ExecutionTaskOut])
def task_detail(task_no: str, db: Session = Depends(get_db)):
    execution = ExecutionService(db)
    task = execution.get_by_task_no(task_no)
    if task is None:
        return APIResponse(success=False, message="任务不存在", data=None)
    return APIResponse(data=_task_out(task, execution))


@router.get("/pending", response_model=APIResponse[list[PendingItem]])
def pending(db: Session = Depends(get_db)):
    """待人工确认队列：L2 动作停在这里等人点。"""
    execution = ExecutionService(db)
    rows = execution.pending_approvals()
    return APIResponse(
        data=[
            PendingItem(
                task_no=t.task_no,
                task_type=t.task_type,
                trigger_ref=t.trigger_ref,
                decided_action=t.decided_action,
                risk_level=t.risk_level,
                rationale=t.rationale,
                evidence=t.evidence,
                approve_deadline=str(t.approve_deadline or ""),
                created_at=str(t.created_at),
            )
            for t in rows
        ]
    )


@router.post("/tasks/{task_no}/approve", response_model=APIResponse[TriggerResponse])
def approve(
    task_no: str,
    approver: str = Query("human"),
    db: Session = Depends(get_db),
):
    """人工批准 L2 动作，批准后继续执行。"""
    _ensure_enabled()
    orch = ExecutionOrchestrator(db)
    try:
        result = orch.approve_and_execute(task_no, approver)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return APIResponse(data=result)


@router.post("/tasks/{task_no}/reject", response_model=APIResponse[dict])
def reject(
    task_no: str,
    approver: str = Query("human"),
    reason: str = Query(""),
    db: Session = Depends(get_db),
):
    """人工拒绝 L2 动作。"""
    execution = ExecutionService(db)
    task = execution.get_by_task_no(task_no)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != STATUS_AWAITING_APPROVAL:
        raise HTTPException(status_code=400, detail=f"任务状态为 {task.status}，不能拒绝")
    execution.reject_by_human(task, approver, reason)
    return APIResponse(data={"task_no": task_no, "status": task.status})


@router.post("/reconcile", response_model=APIResponse[dict])
def reconcile(
    task_no: str | None = Query(None, description="留空则批量核销到期任务"),
    db: Session = Depends(get_db),
):
    """核销：回查动作是否真的解决了问题。"""
    _ensure_enabled()
    svc = ReconcileService(db)
    if task_no:
        return APIResponse(data=svc.reconcile_task(task_no, force=True))
    return APIResponse(data=svc.reconcile_due())


@router.get("/followups", response_model=APIResponse[list[dict]])
def followups(
    status: str = Query("open"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """跟进任务：核销失败或需人工接手的落点。"""
    return APIResponse(data=ReconcileService(db).list_followups(status, limit))


@router.get("/health", response_model=APIResponse[list[HealthOut]])
def health(db: Session = Depends(get_db)):
    """熔断与失败率：外部系统故障时的自我保护状态。"""
    execution = ExecutionService(db)
    rows = execution.health_rows()
    return APIResponse(
        data=[
            HealthOut(
                task_type=r.task_type,
                total_runs=r.total_runs or 0,
                total_failures=r.total_failures or 0,
                consecutive_failures=r.consecutive_failures or 0,
                circuit_open=bool(
                    r.circuit_open_until and r.circuit_open_until > __import__("datetime").datetime.now()
                ),
                circuit_open_until=str(r.circuit_open_until or ""),
            )
            for r in rows
        ]
    )


@router.get("/evidence/{task_no}", response_model=APIResponse[dict])
def evidence_detail(task_no: str, db: Session = Depends(get_db)):
    """单任务的证据明细：证明结论不是编的。"""
    execution = ExecutionService(db)
    task = execution.get_by_task_no(task_no)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        evidence = json.loads(task.evidence or "{}")
    except Exception:  # noqa: BLE001
        evidence = {}
    return APIResponse(
        data={
            "task_no": task.task_no,
            "evidence": evidence,
            "rationale": task.rationale,
            "model_risk_level": task.model_risk_level,
            "server_risk_level": task.risk_level,
        }
    )


# ============================================================
# 经营规程：判定阈值的运营入口
# ============================================================
@router.get("/policies", response_model=APIResponse[list[dict]])
def list_policies(
    category: str | None = Query(None, description="如 logistics / inventory / operations"),
    db: Session = Depends(get_db),
):
    """当前生效的判定阈值。AI 决策时用的就是这里返回的值。"""
    from ..models import BusinessPolicy

    q = db.query(BusinessPolicy)
    if category:
        q = q.filter(BusinessPolicy.category == category)
    rows = q.order_by(BusinessPolicy.category, BusinessPolicy.key).all()
    return APIResponse(
        data=[
            {
                "key": r.key,
                "value": r.value,
                "value_type": r.value_type,
                "category": r.category,
                "description": r.description,
                "updated_at": str(r.updated_at or ""),
            }
            for r in rows
        ]
    )


class PolicyUpdateRequest(BaseModel):
    """只允许改已存在的规程键，避免运营随手新增一个没人消费的配置。"""

    value: str = Field(description="新的阈值")


@router.put("/policies/{key}", response_model=APIResponse[dict])
def update_policy(key: str, payload: PolicyUpdateRequest, db: Session = Depends(get_db)):
    """改阈值即时生效，不重启、不发版。

    与提示词外置同理：判定口径属于运营职责，不该锁在发版流程里。
    代价：阈值不可单测断言（只能靠样本回归），所以阈值变更必须留痕——
    updated_at 就是最简的痕迹，真实系统应再加一张变更审计表。
    """
    from ..models import BusinessPolicy

    row = db.query(BusinessPolicy).filter(BusinessPolicy.key == key).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"规程不存在: {key}")

    old_value = row.value
    row.value = payload.value
    db.commit()
    logger.warning(f"[规程变更] {key}: {old_value} -> {payload.value}")
    return APIResponse(
        data={"key": key, "old_value": old_value, "new_value": row.value},
        message=f"规程已更新，下一次决策立即生效：{key} {old_value} → {payload.value}",
    )