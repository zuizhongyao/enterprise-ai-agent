"""执行账本服务：任务登记、幂等去重、状态机迁移、步级审计、熔断。

核心设计：
1. 幂等键 = sha256(task_type:trigger_ref:action:时间窗)，重复触发返回已有任务。
2. 状态机显式穷举，不允许隐式状态；L2 超时自动 expired，不悬置。
3. 每次状态迁移都留痕，账本可完整回放。
4. 熔断：同 task_type 连续失败达阈值即熔断，防止外部系统故障时疯狂重试。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ..config import settings
from ..models import ExecutionStep, ExecutionTask, TaskTypeState


# ---------- 状态常量（与规划文档 2.3 一致，新增须同步文档） ----------
STATUS_PENDING = "pending_decision"
STATUS_AWAITING_APPROVAL = "awaiting_approval"
STATUS_EXECUTING = "executing"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_COMPENSATING = "compensating"
STATUS_ROLLED_BACK = "rolled_back"
STATUS_NEEDS_HUMAN = "needs_human"
STATUS_RECONCILING = "reconciling"
STATUS_RECONCILED_OK = "reconciled_ok"
STATUS_RECONCILED_BAD = "reconciled_bad"
STATUS_REJECTED_INSUFFICIENT = "rejected_insufficient_evidence"
STATUS_REJECTED_ILLEGAL = "rejected_illegal_action"
STATUS_REJECTED_BY_HUMAN = "rejected_by_human"
STATUS_EXPIRED = "expired"

TERMINAL_STATUSES = {
    STATUS_RECONCILED_OK,
    STATUS_RECONCILED_BAD,
    STATUS_REJECTED_INSUFFICIENT,
    STATUS_REJECTED_ILLEGAL,
    STATUS_REJECTED_BY_HUMAN,
    STATUS_EXPIRED,
    STATUS_ROLLED_BACK,
}

# 合法迁移表：不在表内的迁移一律拒绝，防止状态被随意改写
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    STATUS_PENDING: {
        STATUS_AWAITING_APPROVAL,
        STATUS_EXECUTING,
        STATUS_REJECTED_INSUFFICIENT,
        STATUS_REJECTED_ILLEGAL,
        STATUS_FAILED,
        STATUS_NEEDS_HUMAN,
    },
    STATUS_AWAITING_APPROVAL: {
        STATUS_EXECUTING,
        STATUS_REJECTED_BY_HUMAN,
        STATUS_EXPIRED,
    },
    STATUS_EXECUTING: {
        STATUS_SUCCEEDED,
        STATUS_FAILED,
        STATUS_COMPENSATING,
        STATUS_NEEDS_HUMAN,
    },
    STATUS_COMPENSATING: {STATUS_ROLLED_BACK, STATUS_NEEDS_HUMAN},
    STATUS_SUCCEEDED: {STATUS_RECONCILING, STATUS_RECONCILED_OK, STATUS_RECONCILED_BAD},
    STATUS_FAILED: {STATUS_RECONCILING, STATUS_NEEDS_HUMAN, STATUS_EXECUTING},
    STATUS_RECONCILING: {STATUS_RECONCILED_OK, STATUS_RECONCILED_BAD},
    STATUS_NEEDS_HUMAN: {STATUS_EXECUTING, STATUS_ROLLED_BACK, STATUS_RECONCILED_BAD},
}


class StateTransitionError(RuntimeError):
    """非法状态迁移。宁可报错，也不静默改写状态。"""


class ExecutionService:
    def __init__(self, db: Session):
        self.db = db

    # ============================================================
    # 幂等键
    # ============================================================
    @staticmethod
    def build_idempotency_key(
        task_type: str, trigger_ref: str, action: str, window_hours: int
    ) -> str:
        """时间窗内的同一对象同一动作生成同一把锁。

        为什么带时间窗：去掉的话同一个问题永远只能处理一次；
        不去掉的话，同一个问题每小时都会产生一条新任务。
        """
        now = datetime.now()
        bucket = now.strftime("%Y%m%d%H") if window_hours <= 24 else now.strftime("%Y%m%d")
        raw = f"{task_type}:{trigger_ref}:{action}:{bucket}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def build_task_no(seq: int) -> str:
        return f"TASK-{datetime.now().strftime('%Y%m%d')}-{seq:04d}"

    def _next_seq(self) -> int:
        today = datetime.now().strftime("%Y%m%d")
        count = (
            self.db.query(ExecutionTask)
            .filter(ExecutionTask.task_no.like(f"TASK-{today}-%"))
            .count()
        )
        return count + 1

    # ============================================================
    # 任务登记
    # ============================================================
    def find_by_idempotency(self, key: str) -> ExecutionTask | None:
        return (
            self.db.query(ExecutionTask)
            .filter(ExecutionTask.idempotency_key == key)
            .first()
        )

    def create_task(
        self,
        task_type: str,
        trigger_ref: str,
        trigger_source: str = "manual",
        trigger_payload: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
        idempotency_key: str = "",
    ) -> tuple[ExecutionTask, bool]:
        """创建任务。返回 (任务, 是否重复)。

        重复时不新建，直接返回已有任务——这是幂等的第一道防线。
        """
        if idempotency_key:
            existing = self.find_by_idempotency(idempotency_key)
            if existing:
                return existing, True

        task = ExecutionTask(
            task_no=self.build_task_no(self._next_seq()),
            task_type=task_type,
            trigger_source=trigger_source,
            trigger_ref=trigger_ref,
            trigger_payload=json.dumps(trigger_payload or {}, ensure_ascii=False),
            evidence=json.dumps(evidence or {}, ensure_ascii=False),
            idempotency_key=idempotency_key or self.build_idempotency_key(
                task_type, trigger_ref, "pending", 24
            ),
            status=STATUS_PENDING,
        )
        self.db.add(task)
        self.db.commit()
        self.db.refresh(task)
        return task, False

    # ============================================================
    # 状态迁移
    # ============================================================
    def transition(
        self, task: ExecutionTask, to_status: str, note: str = "", force: bool = False
    ) -> ExecutionTask:
        """受控状态迁移。非法迁移直接抛错，不静默。"""
        current = task.status
        if current == to_status:
            return task
        if not force and to_status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise StateTransitionError(
                f"非法状态迁移: {current} -> {to_status} (task={task.task_no})"
            )
        was_failure = to_status in (STATUS_FAILED, STATUS_NEEDS_HUMAN)
        was_success = to_status in (STATUS_SUCCEEDED, STATUS_RECONCILED_OK)

        task.status = to_status
        if to_status == STATUS_EXECUTING:
            task.executed_at = datetime.now()
        if to_status == STATUS_SUCCEEDED:
            task.executed_at = task.executed_at or datetime.now()
        if to_status in (STATUS_RECONCILED_OK, STATUS_RECONCILED_BAD):
            task.reconciled_at = datetime.now()
        if note:
            task.error_message = note if was_failure else task.error_message

        self.db.commit()
        self.db.refresh(task)

        if was_failure:
            self._record_failure(task.task_type)
        elif was_success:
            self._record_success(task.task_type)
        return task

    def update_decision(
        self,
        task: ExecutionTask,
        action: str,
        params: dict[str, Any],
        risk_level: str,
        model_risk_level: str,
        rationale: str,
        evidence: dict[str, Any] | None = None,
    ) -> ExecutionTask:
        task.decided_action = action
        task.action_params = json.dumps(params, ensure_ascii=False)
        task.risk_level = risk_level
        task.model_risk_level = model_risk_level
        task.rationale = rationale
        if evidence is not None:
            task.evidence = json.dumps(evidence, ensure_ascii=False)
        self.db.commit()
        self.db.refresh(task)
        return task

    def set_receipt(self, task: ExecutionTask, receipt: str, data: dict[str, Any] | None = None) -> None:
        task.external_receipt = json.dumps(
            {"receipt": receipt, "data": data or {}}, ensure_ascii=False
        )
        self.db.commit()

    # ============================================================
    # 步级审计
    # ============================================================
    def add_step(
        self,
        task: ExecutionTask,
        step_type: str,
        tool_name: str = "",
        tool_args: Any = "",
        tool_result: Any = "",
        status: str = "success",
        error_message: str = "",
        duration_ms: int = 0,
    ) -> ExecutionStep:
        step_no = (
            self.db.query(ExecutionStep).filter(ExecutionStep.task_id == task.id).count() + 1
        )
        step = ExecutionStep(
            task_id=task.id,
            step_no=step_no,
            step_type=step_type,
            tool_name=tool_name,
            tool_args=str(tool_args)[:2000],
            tool_result=str(tool_result)[:4000],
            status=status,
            error_message=error_message[:1000],
            duration_ms=duration_ms,
        )
        self.db.add(step)
        self.db.commit()
        return step

    def step_count(self, task: ExecutionTask) -> int:
        return self.db.query(ExecutionStep).filter(ExecutionStep.task_id == task.id).count()

    def steps(self, task: ExecutionTask) -> list[ExecutionStep]:
        return (
            self.db.query(ExecutionStep)
            .filter(ExecutionStep.task_id == task.id)
            .order_by(ExecutionStep.step_no)
            .all()
        )

    # ============================================================
    # 待确认队列（L2 人工闸门）
    # ============================================================
    def set_awaiting_approval(self, task: ExecutionTask) -> ExecutionTask:
        task.approve_deadline = datetime.now() + timedelta(
            minutes=settings.APPROVAL_TTL_MINUTES
        )
        return self.transition(task, STATUS_AWAITING_APPROVAL)

    def approve(self, task: ExecutionTask, approver: str = "human") -> ExecutionTask:
        task.approved_by = approver
        task.approve_deadline = None
        self.db.commit()
        return self.transition(task, STATUS_EXECUTING)

    def reject_by_human(self, task: ExecutionTask, approver: str = "human", reason: str = "") -> ExecutionTask:
        task.approved_by = approver
        task.approve_deadline = None
        return self.transition(task, STATUS_REJECTED_BY_HUMAN, note=reason or "人工拒绝")

    def pending_approvals(self) -> list[ExecutionTask]:
        return (
            self.db.query(ExecutionTask)
            .filter(ExecutionTask.status == STATUS_AWAITING_APPROVAL)
            .order_by(ExecutionTask.created_at.desc())
            .all()
        )

    def expire_overdue_approvals(self) -> int:
        """超时未审批 → expired。悬置的待办比明确失败更危险。"""
        now = datetime.now()
        expired = 0
        rows = (
            self.db.query(ExecutionTask)
            .filter(
                ExecutionTask.status == STATUS_AWAITING_APPROVAL,
                ExecutionTask.approve_deadline != None,  # noqa: E711
                ExecutionTask.approve_deadline < now,
            )
            .all()
        )
        for task in rows:
            self.transition(task, STATUS_EXPIRED, note="审批超时，自动放弃")
            expired += 1
        return expired

    # ============================================================
    # 熔断
    # ============================================================
    def _state_row(self, task_type: str) -> TaskTypeState:
        row = (
            self.db.query(TaskTypeState)
            .filter(TaskTypeState.task_type == task_type)
            .first()
        )
        if row is None:
            row = TaskTypeState(task_type=task_type)
            self.db.add(row)
            self.db.commit()
            self.db.refresh(row)
        return row

    def _record_failure(self, task_type: str) -> None:
        row = self._state_row(task_type)
        row.total_runs = (row.total_runs or 0) + 1
        row.total_failures = (row.total_failures or 0) + 1
        row.consecutive_failures = (row.consecutive_failures or 0) + 1
        row.last_failure_at = datetime.now()
        if row.consecutive_failures >= settings.CIRCUIT_BREAKER_THRESHOLD:
            row.circuit_open_until = datetime.now() + timedelta(
                minutes=settings.CIRCUIT_BREAKER_COOLDOWN_MINUTES
            )
        self.db.commit()

    def _record_success(self, task_type: str) -> None:
        row = self._state_row(task_type)
        row.total_runs = (row.total_runs or 0) + 1
        row.consecutive_failures = 0
        self.db.commit()

    def is_circuit_open(self, task_type: str) -> tuple[bool, datetime | None]:
        row = (
            self.db.query(TaskTypeState)
            .filter(TaskTypeState.task_type == task_type)
            .first()
        )
        if row is None or row.circuit_open_until is None:
            return False, None
        if row.circuit_open_until > datetime.now():
            return True, row.circuit_open_until
        # 冷却期已过，自动复位
        row.circuit_open_until = None
        row.consecutive_failures = 0
        self.db.commit()
        return False, None

    def health_rows(self) -> list[TaskTypeState]:
        return self.db.query(TaskTypeState).all()

    # ============================================================
    # 查询
    # ============================================================
    def get_by_task_no(self, task_no: str) -> ExecutionTask | None:
        return (
            self.db.query(ExecutionTask)
            .filter(ExecutionTask.task_no == task_no)
            .first()
        )

    def list_tasks(
        self, status: str | None = None, task_type: str | None = None, limit: int = 50
    ) -> list[ExecutionTask]:
        q = self.db.query(ExecutionTask)
        if status:
            q = q.filter(ExecutionTask.status == status)
        if task_type:
            q = q.filter(ExecutionTask.task_type == task_type)
        return q.order_by(ExecutionTask.created_at.desc()).limit(limit).all()

    def due_for_reconcile(self) -> list[ExecutionTask]:
        """已成功执行且已过核销等待期的任务。"""
        cutoff = datetime.now() - timedelta(hours=settings.RECONCILE_AFTER_HOURS)
        return (
            self.db.query(ExecutionTask)
            .filter(
                ExecutionTask.status == STATUS_SUCCEEDED,
                ExecutionTask.executed_at != None,  # noqa: E711
                ExecutionTask.executed_at <= cutoff,
            )
            .all()
        )