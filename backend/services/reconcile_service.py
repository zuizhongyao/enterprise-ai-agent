"""核销服务：回查「动作执行之后，问题真的解决了吗」。

为什么必须有这一层：
建了工单 ≠ 问题解决。没有核销的系统只是通知器，会不断产生「已处理」的假象。
核销把「我做了什么」和「做成了没有」区分开，这是执行型系统自我验证的唯一手段。

核销失败（reconciled_bad）不重试原动作——问题没解决时重复执行通常无效，
且会放大污染。正确做法是生成跟进任务，交人工判断。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ..core.task_catalog import get_task_definition
from ..models import FollowupTask
from ..services.execution_service import (
    STATUS_RECONCILED_BAD,
    STATUS_RECONCILED_OK,
    STATUS_RECONCILING,
    STATUS_SUCCEEDED,
    ExecutionService,
    StateTransitionError,
)


class ReconcileService:
    def __init__(self, db: Session):
        self.db = db
        self.execution = ExecutionService(db)

    def reconcile_task(self, task_no: str, force: bool = False) -> dict[str, Any]:
        """回查单个任务的实际业务状态。"""
        task = self.execution.get_by_task_no(task_no)
        if task is None:
            return {"task_no": task_no, "error": "任务不存在"}
        if task.status != STATUS_SUCCEEDED and not force:
            return {
                "task_no": task_no,
                "skipped": True,
                "reason": f"状态为 {task.status}，无需核销",
            }

        task_def = get_task_definition(task.task_type)
        if task_def is None or task_def.reconcile_check is None:
            return {
                "task_no": task_no,
                "skipped": True,
                "reason": "该任务类型未定义核销判据",
            }

        # 先标记 reconciling（状态机允许 succeeded → reconciling）
        if task.status == STATUS_SUCCEEDED:
            try:
                self.execution.transition(task, STATUS_RECONCILING)
            except StateTransitionError:
                pass

        ok, actual = task_def.reconcile_check(self.db, task.trigger_ref)
        task.reconcile_result = json.dumps(actual, ensure_ascii=False)
        self.db.commit()

        target = STATUS_RECONCILED_OK if ok else STATUS_RECONCILED_BAD
        try:
            self.execution.transition(task, target)
        except StateTransitionError:
            task.status = target
            task.reconciled_at = datetime.now()
            self.db.commit()

        self.execution.add_step(
            task,
            "reconcile",
            "",
            task.trigger_ref,
            actual,
            "success" if ok else "failed",
            "" if ok else "动作已执行但业务状态未改善",
        )

        result: dict[str, Any] = {
            "task_no": task_no,
            "reconciled_ok": ok,
            "actual": actual,
            "status": task.status,
        }

        if not ok:
            followup = self._create_followup(task, actual)
            result["followup_id"] = followup.id
            result["message"] = "核销失败：动作已执行但问题未解决，已生成跟进任务"

        return result

    def _create_followup(self, task, actual: dict[str, Any]) -> FollowupTask:
        """核销失败时生成人工跟进任务（而不是重试原动作）。"""
        existing = (
            self.db.query(FollowupTask)
            .filter(
                FollowupTask.source_task_no == task.task_no,
                FollowupTask.status == "open",
            )
            .first()
        )
        if existing:
            return existing

        followup = FollowupTask(
            source_task_no=task.task_no,
            task_type=task.task_type,
            trigger_ref=task.trigger_ref,
            title=f"核销未通过：{task.trigger_ref} 需人工复核",
            reason=(
                f"任务 {task.task_no} 的动作「{task.decided_action}」已执行，"
                f"但回查发现业务状态未改善。实际状态：{json.dumps(actual, ensure_ascii=False)}"
            ),
            assignee="运营主管",
            priority="high",
            status="open",
        )
        self.db.add(followup)
        self.db.commit()
        self.db.refresh(followup)
        return followup

    def reconcile_due(self) -> dict[str, Any]:
        """批量核销已过等待期的任务（供定时任务调用）。"""
        expired = self.execution.expire_overdue_approvals()
        due = self.execution.due_for_reconcile()
        results = [self.reconcile_task(t.task_no) for t in due]
        ok_count = sum(1 for r in results if r.get("reconciled_ok"))
        bad_count = sum(1 for r in results if r.get("reconciled_ok") is False)
        return {
            "scanned": len(due),
            "reconciled_ok": ok_count,
            "reconciled_bad": bad_count,
            "expired_approvals": expired,
            "details": results,
        }

    def list_followups(self, status: str = "open", limit: int = 50) -> list[dict[str, Any]]:
        q = self.db.query(FollowupTask)
        if status:
            q = q.filter(FollowupTask.status == status)
        rows = q.order_by(FollowupTask.created_at.desc()).limit(limit).all()
        return [
            {
                "id": r.id,
                "source_task_no": r.source_task_no,
                "trigger_ref": r.trigger_ref,
                "title": r.title,
                "reason": r.reason,
                "assignee": r.assignee,
                "priority": r.priority,
                "status": r.status,
                "created_at": str(r.created_at),
            }
            for r in rows
        ]