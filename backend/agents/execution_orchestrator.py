"""执行化改造的编排入口：事件 → 识别 → 决策 → 闸门 → 执行 → 归档。

与旧 manager_agent 的分工：
- manager_agent：人提问 → 三个业务 Agent 算数 → AI 写总结（分析型，保留）
- ExecutionOrchestrator：事件触发 → AI 选动作 → 真执行 → 核销（执行型，新增）
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from ..config import settings
from ..core.task_catalog import TaskDefinition, get_task_definition
from ..core.tool_registry import tool_registry
from ..schemas.execution import DecisionResult, TriggerResponse
from ..services.execution_service import (
    STATUS_AWAITING_APPROVAL,
    STATUS_EXECUTING,
    STATUS_SUCCEEDED,
    ExecutionService,
)
from ..models import ExecutionTask
from .executor_agent import ActionDecider, Executor

L2_RISK = "L2"


class ExecutionOrchestrator:
    def __init__(self, db: Session):
        self.db = db
        self.execution = ExecutionService(db)
        self.decider = ActionDecider(db)
        self.executor = Executor(db, self.execution)

    # ============================================================
    # 入口：事件触发
    # ============================================================
    async def trigger(
        self,
        task_type: str,
        trigger_ref: str,
        source: str = "manual",
        payload: dict[str, Any] | None = None,
        auto_execute: bool = True,
    ) -> TriggerResponse:
        task_def = get_task_definition(task_type)
        if task_def is None:
            raise ValueError(f"未知任务类型: {task_type}")

        # ---------- 熔断检查：外部系统可能已故障，先别动 ----------
        circuit_open, until = self.execution.is_circuit_open(task_type)
        if circuit_open:
            task, dup = self.execution.create_task(
                task_type=task_type,
                trigger_ref=trigger_ref,
                trigger_source=source,
                trigger_payload=payload,
                idempotency_key=self.execution.build_idempotency_key(
                    task_type, trigger_ref, "circuit", 1
                ),
            )
            self.execution.add_step(
                task, "decide", "", "", f"熔断中，截止 {until}", "skipped", "熔断跳决"
            )
            self.execution.transition(task, "needs_human", note=f"熔断中，转人工。恢复时间 {until}")
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task_type,
                message=f"该任务类型已熔断，转人工。恢复时间 {until}",
            )

        # ---------- 证据构建（确定性，不含模型生成） ----------
        evidence = task_def.evidence_builder(self.db, trigger_ref)
        evidence_dict = dict(evidence.data)
        # 把缺失项写进证据，让决策层能看到「缺什么」
        if evidence.missing:
            evidence_dict["_missing_evidence"] = evidence.missing

        if not auto_execute:
            task, dup = self.execution.create_task(
                task_type, trigger_ref, source, payload, evidence_dict
            )
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task_type,
                message="任务已登记，未决策",
            )

        if not evidence.complete:
            # 证据不足：不决策，直接拒绝并转人工。宁可不动，不可乱动。
            task, dup = self.execution.create_task(
                task_type, trigger_ref, source, payload, evidence_dict,
                idempotency_key=self.execution.build_idempotency_key(
                    task_type, trigger_ref, "insufficient", 24
                ),
            )
            if dup:
                return self._dup_response(task, task_type)
            self.execution.add_step(
                task, "query", "", "", evidence_dict, "success",
                f"证据不足: {evidence.missing}",
            )
            self.execution.transition(
                task, "rejected_insufficient_evidence",
                note=f"证据不完整: {', '.join(evidence.missing)}",
            )
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task_type,
                message=f"证据不足，未执行：{', '.join(evidence.missing)}",
            )

        # ---------- 决策 ----------
        decision = await self.decider.decide(task_def, evidence_dict, evidence.facts)
        action_key = decision.action or ("no_action" if decision.kind == "no_action" else "rejected")
        window = task_def.idempotency_window_hours
        idem = self.execution.build_idempotency_key(task_type, trigger_ref, action_key, window)
        task, dup = self.execution.create_task(
            task_type, trigger_ref, source, payload, evidence_dict, idempotency_key=idem
        )
        if dup:
            return self._dup_response(task, task_type)

        self.execution.add_step(
            task, "query", "", "", evidence_dict, "success", "", 0
        )
        self.execution.add_step(
            task, "decide", "", json.dumps(decision.model_dump(), ensure_ascii=False)[:1500],
            decision.kind, "success" if decision.kind == "action" else "skipped",
        )

        # ---------- 决策被拒 ----------
        if decision.kind != "action":
            self.executor.mark_rejected(task, decision)
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task_type,
                message=decision.rejection_reason or "未产生动作",
            )

        # ---------- 写入决策 ----------
        self.execution.update_decision(
            task,
            action=decision.action,
            params=decision.params,
            risk_level=decision.risk_level,
            model_risk_level=decision.model_risk_level,
            rationale=decision.rationale,
            evidence=evidence_dict,
        )

        # ---------- 闸门：L2 停等人工 ----------
        if decision.risk_level == L2_RISK:
            self.execution.set_awaiting_approval(task)
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task_type,
                decided_action=decision.action, risk_level=decision.risk_level,
                needs_approval=True,
                message=f"L2 动作 {decision.action} 需人工确认，已进入待确认队列",
            )

        # ---------- L0/L1 直接执行 ----------
        return self._execute_and_finalize(task, task_def)

    # ============================================================
    # 执行 + 结果归档
    # ============================================================
    def _execute_and_finalize(
        self, task: ExecutionTask, task_def: TaskDefinition
    ) -> TriggerResponse:
        self.execution.transition(task, STATUS_EXECUTING)

        # 步数上限：真正生效的防循环（此前 MAX_TOOL_CALLS 从未被读取）
        if self.execution.step_count(task) > settings.MAX_STEPS_PER_TASK:
            self.execution.transition(
                task, "needs_human", note=f"超出单任务最大步数 {settings.MAX_STEPS_PER_TASK}"
            )
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task.task_type,
                message="超出步数上限，转人工",
            )

        result = self.executor.run_action(task, task_def)

        if result.uncertain:
            # 不确定态：不回写成功也不重试，交人工核实
            task.error_message = result.message
            self.db.commit()
            self.execution.transition(task, "needs_human", note=result.message)
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task.task_type,
                decided_action=task.decided_action, risk_level=task.risk_level,
                message=f"结果不确定，已转人工核实：{result.message}",
            )

        if not result.ok:
            self.executor.handle_failure(task, task_def, result.message or "执行失败")
            return TriggerResponse(
                task_no=task.task_no, status=task.status, task_type=task.task_type,
                decided_action=task.decided_action, risk_level=task.risk_level,
                message=f"执行失败，已补偿并转人工：{result.message}",
            )

        self.execution.set_receipt(task, result.receipt, result.data)
        self.execution.transition(task, STATUS_SUCCEEDED)
        return TriggerResponse(
            task_no=task.task_no, status=task.status, task_type=task.task_type,
            decided_action=task.decided_action, risk_level=task.risk_level,
            message=f"执行成功：{result.message}",
            receipt=result.receipt,
        )

    # ============================================================
    # 人工审批后继续执行
    # ============================================================
    def approve_and_execute(self, task_no: str, approver: str = "human") -> TriggerResponse:
        task = self.execution.get_by_task_no(task_no)
        if task is None:
            raise ValueError(f"任务不存在: {task_no}")
        if task.status != STATUS_AWAITING_APPROVAL:
            raise ValueError(f"任务状态为 {task.status}，不能审批")

        task_def = get_task_definition(task.task_type)
        if task_def is None:
            raise ValueError(f"未知任务类型: {task.task_type}")

        self.execution.approve(task, approver)
        return self._execute_and_finalize(task, task_def)

    def _dup_response(self, task: ExecutionTask, task_type: str) -> TriggerResponse:
        self.execution.add_step(
            task, "decide", "", "", "幂等命中，跳过", "skipped", "重复触发"
        )
        return TriggerResponse(
            task_no=task.task_no, status=task.status, task_type=task_type,
            decided_action=task.decided_action, risk_level=task.risk_level,
            duplicate=True, message="同一时间窗内已处理过，返回既有任务（幂等）",
        )

    # ============================================================
    # 巡检：扫描所有可自动发现的任务（供 n8n 定时调用）
    # ============================================================
    async def scan(self, task_types: list[str] | None = None) -> list[TriggerResponse]:
        """扫描业务库，自动发现需要处理的事件。

        注意：扫描只负责「发现」，所有判断仍走 trigger 的完整链路。
        """
        results: list[TriggerResponse] = []
        types = task_types or ["order_delayed", "inventory_low", "task_overdue"]

        if "order_delayed" in types:
            from ..models import Order
            from ..services.logistics_service import LogisticsService

            svc = LogisticsService(self.db)
            for d in svc.detect_delayed_orders():
                results.append(
                    await self.trigger(
                        "order_delayed", d.order_no, source="scan",
                        payload={"days_overdue": d.days_overdue, "status": d.status},
                    )
                )

        if "inventory_low" in types:
            from ..services.logistics_service import LogisticsService

            svc = LogisticsService(self.db)
            for item in svc.detect_low_stock():
                results.append(
                    await self.trigger(
                        "inventory_low", item["product_id"], source="scan", payload=item
                    )
                )

        if "task_overdue" in types:
            from ..services.operations_service import OperationsService

            svc = OperationsService(self.db)
            for t in svc.get_overdue_tasks(svc.list_tasks()):
                results.append(
                    await self.trigger(
                        "task_overdue", str(t.id), source="scan", payload={"title": t.title}
                    )
                )

        return results

    # ============================================================
    # 能力清单：给前端/文档用的自描述
    # ============================================================
    @staticmethod
    def describe_capabilities() -> dict[str, Any]:
        from ..core.task_catalog import TASK_CATALOG

        return {
            "task_types": [
                {
                    "task_type": t.task_type,
                    "display_name": t.display_name,
                    "required_evidence": list(t.required_evidence),
                    "allowed_actions": [
                        {
                            "action": name,
                            "risk_level": meta["risk"],
                            "description": meta["description"],
                            "requires": meta.get("requires", []),
                        }
                        for name, meta in t.allowed_actions.items()
                    ],
                    "forbidden_actions": list(t.forbidden_actions),
                }
                for t in TASK_CATALOG.values()
            ],
            "tools": [s.to_public_dict() for s in tool_registry.specs()],
            "gates": {
                "L0": "只读，自动放行",
                "L1": "可逆写，自动执行 + 幂等 + 可撤销",
                "L2": "不可逆，人工确认，超时自动放弃",
            },
        }