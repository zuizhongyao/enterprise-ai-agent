"""执行 Agent：决策 + 执行。

回答两个核心问题：
- AI 如何根据执行结果决定下一步？→ ActionDecider 在动作目录内选动作，Executor 把结果回写账本，失败走补偿/降级。
- AI 执行失败时怎么恢复？→ 不确定态反查、补偿、降级为人工、熔断。

四道校验（顺序不可乱）：
1. Pydantic 校验：字段/类型/枚举
2. 白名单校验：action ∈ 任务目录 allowed_actions
3. 证据完整性校验：required_evidence 全非空
4. 风险等级覆盖：以 ToolSpec 为准，模型自报仅记录不采信
"""
from __future__ import annotations

import json
import time
from typing import Any

from sqlalchemy.orm import Session

from ..config import settings
from ..core.llm_service import LLMService
from ..core.task_catalog import TaskDefinition, get_task_definition
from ..core.timeout import call_with_timeout
from ..core.tool_impls import ToolContext, lookup_by_receipt
from ..core.tool_registry import ToolResult, tool_registry
from ..schemas.execution import ActionDecision, DecisionResult, NoAction
from ..services.policy_service import PolicyService
from ..services.execution_service import (
    STATUS_EXECUTING,
    STATUS_FAILED,
    STATUS_NEEDS_HUMAN,
    STATUS_REJECTED_ILLEGAL,
    STATUS_REJECTED_INSUFFICIENT,
    STATUS_SUCCEEDED,
    ExecutionService,
    StateTransitionError,
)
from ..models import ExecutionTask


class ActionDecider:
    """在受控动作目录内选择一个动作。"""

    def __init__(self, db: Session, llm: LLMService | None = None):
        self.db = db
        self.llm = llm or LLMService()
        self.policy = PolicyService(db)

    # ============================================================
    # 严重度评分：替代「单点阈值 + if-else」
    #
    # 为什么不用分类：单一维度判都会误判——逾期 6 天但金额 200 元的订单，
    # 与逾期 2 天但金额 3 万元的订单，后者更该升级；
    # 只看逾期天数会把前者判成「严重」，只看金额又漏掉前者。
    # 梯度累加让弱信号叠加成强信号，单一弱信号又不直接触发升级。
    #
    # 权重来自 business_policies 表（category=logistics），改表即改判定口径。
    # ============================================================
    def score_order_delay(self, evidence: dict[str, Any]) -> tuple[float, list[str]]:
        days = int(evidence.get("days_overdue") or 0)
        amount = float(evidence.get("amount") or 0)
        tickets = int(evidence.get("open_ticket_count") or 0)

        severe_days = self.policy.get_int("logistics.severe_delay_days", 5)
        comp_line = self.policy.get_float("logistics.compensation_threshold", 5000.0)

        score = 0.0
        reasons: list[str] = []

        # 逾期：超过严重线才算分，按倍数梯度累加
        if severe_days > 0 and days >= severe_days:
            score += 0.35
            reasons.append(f"逾期 {days} 天，已达严重线 {severe_days} 天")
            if days >= severe_days * 2:
                score += 0.15
                reasons.append(f"逾期超过严重线两倍（{severe_days * 2} 天）")

        # 金额：跨过赔付审批线，说明一旦处置不当损失可量化
        if comp_line > 0 and amount >= comp_line:
            score += 0.3
            reasons.append(f"金额 {amount} 元超过赔付审批线 {comp_line} 元")
            if amount >= comp_line * 2:
                score += 0.1
                reasons.append(f"金额超过审批线两倍（{comp_line * 2} 元）")

        # 已有未关闭工单：说明前序处置未生效，重复建单无意义
        if tickets > 0:
            score += 0.25
            reasons.append(f"存在 {tickets} 条未关闭工单，前序处置未生效")

        return round(min(score, 1.0), 2), reasons

    def _build_prompt(self, task_def: TaskDefinition, evidence: dict[str, Any], facts: list[str]) -> tuple[str, str]:
        action_lines = []
        for name, meta in task_def.allowed_actions.items():
            spec_desc = ""
            if tool_registry.has_spec(meta["tool"]):
                spec_desc = tool_registry.spec(meta["tool"]).describe()
            action_lines.append(
                f"- {name} (风险 {meta['risk']}): {meta['description']}"
                f"{' | 工具签名: ' + spec_desc if spec_desc else ''}"
                f"{' | 前置条件: ' + ','.join(meta['requires']) if meta.get('requires') else ''}"
            )

        system_prompt = (
            f"你是企业{task_def.display_name}的处置决策助手。\n"
            f"你只能在下面这些动作中选择，不得发明任何新动作：\n"
            + "\n".join(action_lines)
            + f"\n\n明确禁止的动作（不存在）：{', '.join(task_def.forbidden_actions) or '无'}\n"
            + "\n当前生效的经营规程（阈值以此为准，不要用你自己的常识替代）：\n"
            + "\n".join(f"- {k} = {v}" for k, v in self.policy.snapshot().items())
            + "\n\n决策规则：\n"
            "1. 只能从上述动作中选一个，动作名必须完全一致。\n"
            "2. 若证据不足以支撑任何动作，返回 no_action 并说明缺什么。\n"
            "3. 涉及金额或对外承诺的动作，risk_level 必须标 L2。\n"
            "4. 只引用证据中出现的数值，禁止推算、禁止编造。\n"
            "5. 若该问题已有未关闭工单，不要重复建单，考虑升级或通知。\n"
            "6. 是否属于严重情况，按上述规程阈值判断，不要自行设阈值。\n"
            "\n输出严格 JSON，两选一：\n"
            '{"kind":"action","action":"动作名","params":{...},"risk_level":"L1",'
            '"rationale":"理由","evidence_refs":["字段名"],"confidence":0.8}\n'
            '{"kind":"no_action","reason":"原因","missing_evidence":["字段名"]}'
        )

        user_prompt = (
            f"任务类型：{task_def.display_name}（{task_def.task_type}）\n\n"
            f"业务事实：\n" + "\n".join(f"- {f}" for f in facts) + "\n\n"
            f"完整证据（JSON）：\n{json.dumps(evidence, ensure_ascii=False, indent=2)}\n\n"
            "请给出决策。"
        )
        return system_prompt, user_prompt

    def _mock_decision(self, task_def: TaskDefinition, evidence: dict[str, Any]) -> dict[str, Any]:
        """mock 模式下的确定性决策：只为了零 Key 能跑通，不代表真实智能水平。

        规则与真实模型要遵守的约束完全一致：只用证据中的事实、不越出 действие目录。
        真实模型在同样输入下会自己权衡金额/逾期天数/客户等级，这里用简单阈值模拟。
        """
        e = evidence

        if task_def.task_type == "order_delayed":
            days = int(e.get("days_overdue") or 0)
            amount = float(e.get("amount") or 0)
            open_tickets = int(e.get("open_ticket_count") or 0)
            severe_days = self.policy.get_int("logistics.severe_delay_days", 5)
            comp_line = self.policy.get_float("logistics.compensation_threshold", 5000.0)
            score, score_reasons = self.score_order_delay(e)

            # 高严重度 → 判断是否需赔付（L2，会触发人工闸门）
            # 阈值全部来自 business_policies，不写死在代码里
            if days >= severe_days and amount >= comp_line:
                return {
                    "kind": "action",
                    "action": "mark_order_compensated",
                    "params": {
                        "order_no": e.get("order_no"),
                        "amount": round(amount * 0.05, 2),
                        "reason": f"逾期 {days} 天且金额 {amount} 元，按规程给予补偿",
                    },
                    "risk_level": "L2",
                    "rationale": (
                        f"严重度 {score}（{'；'.join(score_reasons) or '常规'}），"
                        f"逾期 {days} 天超 {severe_days} 天线、金额 {amount} 元超 {comp_line} 元线，建议补偿"
                    ),
                    "evidence_refs": ["days_overdue", "amount"],
                    "confidence": 0.72,
                }

            # 已有未关闭工单 → 不重复建单，改为升级
            if open_tickets > 0:
                return {
                    "kind": "action",
                    "action": "escalate_supervisor",
                    "params": {
                        "title": f"订单 {e.get('order_no')} 已建单但逾期 {days} 天仍未解决",
                        "assignee": "物流主管",
                        "reason": f"已有 {open_tickets} 条未关闭工单，逾期 {days} 天",
                        "priority": "high" if days >= severe_days else "medium",
                    },
                    "risk_level": "L1",
                    "rationale": (
                        f"严重度 {score}（{'；'.join(score_reasons) or '常规'}），"
                        "已有工单仍在处理，重复建单无意义，升级主管介入"
                    ),
                    "evidence_refs": ["open_ticket_count", "days_overdue"],
                    "confidence": 0.8,
                }

            # 常规：建工单跟进
            return {
                "kind": "action",
                "action": "create_ticket",
                "params": {
                    "order_no": e.get("order_no"),
                    "reason": "物流超时，超过预计送达日期",
                    "severity": "high" if days >= severe_days else "medium",
                    "assignee": "物流部",
                },
                "risk_level": "L1",
                "rationale": (
                    f"严重度 {score}（{'；'.join(score_reasons) or '常规'}），"
                    f"订单逾期 {days} 天且无未关闭工单，建单交物流部跟进"
                ),
                "evidence_refs": ["days_overdue", "open_ticket_count"],
                "confidence": 0.85,
            }

        if task_def.task_type == "inventory_low":
            gap = int(e.get("gap") or 0)
            safety = int(e.get("safety_stock") or 0)
            ratio = self.policy.get_float("inventory.severe_gap_ratio", 0.5)
            severe = safety > 0 and gap / safety >= ratio
            if severe:
                return {
                    "kind": "action",
                    "action": "escalate_supervisor",
                    "params": {
                        "title": f"{e.get('product_name')} 缺货 {gap} 件，缺口超安全库存 {ratio:.0%}",
                        "assignee": "供应链主管",
                        "reason": f"缺口 {gap}/{safety}，属严重缺货",
                        "priority": "high",
                    },
                    "risk_level": "L1",
                    "rationale": (
                        f"缺口 {gap} 件占安全库存 {safety} 的 {gap / safety:.0%}，"
                        f"超过规程阈值 {ratio:.0%}，需升级处理"
                    ),
                    "evidence_refs": ["gap", "safety_stock"],
                    "confidence": 0.8,
                }
            return {
                "kind": "action",
                "action": "create_todo",
                "params": {
                    "title": f"补货：{e.get('product_name')}（缺 {gap} 件）",
                    "assignee": "采购部",
                    "reason": f"库存 {e.get('quantity')} 低于安全库存 {safety}",
                    "priority": "medium",
                },
                "risk_level": "L1",
                "rationale": f"库存低于安全线 {gap} 件，创建补货待办",
                "evidence_refs": ["gap"],
                "confidence": 0.85,
            }

        if task_def.task_type == "task_overdue":
            days = int(e.get("overdue_days") or 0)
            escalate_days = self.policy.get_int("operations.overdue_escalate_days", 5)
            if days >= escalate_days:
                return {
                    "kind": "action",
                    "action": "escalate_supervisor",
                    "params": {
                        "title": f"任务「{e.get('title')}」逾期 {days} 天",
                        "assignee": "部门主管",
                        "reason": f"逾期 {days} 天未完成",
                        "priority": "high",
                    },
                    "risk_level": "L1",
                    "rationale": f"逾期 {days} 天，超过规程阈值 {escalate_days} 天，升级主管",
                    "evidence_refs": ["overdue_days"],
                    "confidence": 0.8,
                }
            return {
                "kind": "action",
                "action": "remind_owner",
                "params": {
                    "recipient": e.get("assignee") or "责任人",
                    "subject": f"任务「{e.get('title')}」已逾期 {days} 天",
                    "body": f"任务截止 {e.get('deadline')}，目前状态 {e.get('status')}，请尽快处理。",
                    "channel": "internal",
                },
                "risk_level": "L1",
                "rationale": f"逾期 {days} 天，先提醒责任人",
                "evidence_refs": ["overdue_days", "assignee"],
                "confidence": 0.85,
            }

        return {
            "kind": "no_action",
            "reason": "mock 模式未覆盖该任务类型",
            "missing_evidence": [],
        }

    async def decide(
        self, task_def: TaskDefinition, evidence: dict[str, Any], facts: list[str]
    ) -> DecisionResult:
        """调用模型并做四道校验。任何一道不过都不执行。"""
        # mock 模式：通用 mock 输出不含 action 字段，必然校验失败。
        # 为保证「零 Key 可跑通」这一项目原则，这里用确定性规则代替模型做决策，
        # 但校验链路完全一致（白名单/证据/风险覆盖照常执行）。
        if getattr(self.llm, "provider", "") == "mock":
            raw = self._mock_decision(task_def, evidence)
        else:
            system_prompt, user_prompt = self._build_prompt(task_def, evidence, facts)
            try:
                raw = await self.llm.generate_json(system_prompt, user_prompt)
            except Exception as exc:  # noqa: BLE001
                # 模型两次都无法输出合法 JSON：不猜、不降级到默认动作，直接拒绝
                return DecisionResult(
                    kind="rejected",
                    rejection_reason=f"模型输出无法解析为 JSON: {exc}",
                    provider=getattr(self.llm, "provider", ""),
                )

        kind = str(raw.get("kind", "action")).lower()

        # ---------- 模型明确表示不需要动作 ----------
        if kind == "no_action":
            try:
                no_action = NoAction(**raw)
            except Exception as exc:  # noqa: BLE001
                return DecisionResult(kind="rejected", rejection_reason=f"NoAction 校验失败: {exc}")
            return DecisionResult(
                kind="no_action",
                rejection_reason=no_action.reason,
                rationale=no_action.reason,
                provider=getattr(self.llm, "provider", ""),
            )

        # ---------- 第 1 道：Pydantic ----------
        try:
            decision = ActionDecision(**raw)
        except Exception as exc:  # noqa: BLE001
            return DecisionResult(
                kind="rejected",
                action=str(raw.get("action", "")),
                rejection_reason=f"ActionDecision 校验失败: {exc}",
            )

        # ---------- 第 2 道：白名单 ----------
        if not task_def.is_allowed(decision.action):
            return DecisionResult(
                kind="rejected",
                action=decision.action,
                rejection_reason=(
                    f"动作不在允许列表内: {decision.action}；"
                    f"可选: {', '.join(task_def.action_names())}"
                ),
                rationale=decision.rationale,
                model_risk_level=decision.risk_level,
            )

        # ---------- 第 3 道：证据完整性 ----------
        for field in task_def.required_evidence:
            if not evidence.get(field):
                return DecisionResult(
                    kind="rejected",
                    action=decision.action,
                    rejection_reason=f"关键证据缺失: {field}，不允许执行",
                    model_risk_level=decision.risk_level,
                )
        for field in task_def.action_requires(decision.action):
            if not evidence.get(field):
                return DecisionResult(
                    kind="rejected",
                    action=decision.action,
                    rejection_reason=f"动作前置条件缺失: {field}（如客户联系方式），不允许执行",
                    model_risk_level=decision.risk_level,
                )

        # ---------- 第 4 道：风险等级以服务端为准 ----------
        tool_name = task_def.allowed_actions[decision.action]["tool"]
        server_risk = decision.risk_level
        if tool_registry.has_spec(tool_name):
            server_risk = tool_registry.spec(tool_name).risk_level
        elif task_def.allowed_actions[decision.action].get("risk"):
            server_risk = task_def.allowed_actions[decision.action]["risk"]

        return DecisionResult(
            kind="action",
            action=decision.action,
            params=decision.params,
            risk_level=server_risk,
            model_risk_level=decision.risk_level,
            rationale=decision.rationale,
            confidence=decision.confidence,
            provider=getattr(self.llm, "provider", ""),
        )


class Executor:
    """执行决策：幂等、回执、不确定态反查、补偿、降级。"""

    def __init__(self, db: Session, execution: ExecutionService | None = None):
        self.db = db
        self.execution = execution or ExecutionService(db)

    def _resolve_tool(self, task_def: TaskDefinition, action: str) -> tuple[str, Any]:
        meta = task_def.allowed_actions[action]
        tool_name = meta["tool"]
        spec = tool_registry.spec(tool_name)
        return tool_name, spec

    def _can_offload(self) -> bool:
        """能否把工具调用挪到工作线程，以获得真实的超时控制。

        内存 SQLite 的每个连接是各自独立的库，且 sqlite3 默认不允许跨线程使用，
        挪到工作线程既查不到数据、也会抛 ProgrammingError。
        这种场景退回同步直调：超时保护失效，但行为正确——
        宁可少一层保护，也不能为了演示超时把主链路打坏。
        """
        try:
            url = str(self.db.get_bind().engine.url)
        except Exception:  # noqa: BLE001
            return False
        return ":memory:" not in url

    def _invoke(self, spec, params: dict, ctx: ToolContext) -> ToolResult:
        """按 ToolSpec.timeout 限定调用时长，真正让「不确定态」可达。"""
        if spec.params_model:
            call = lambda: spec.func(ctx, spec.params_model(**params))  # noqa: E731
        else:
            call = lambda: spec.func(ctx)  # noqa: E731

        timeout = spec.timeout or settings.TOOL_CALL_TIMEOUT
        if not timeout or timeout <= 0 or not self._can_offload():
            return call()
        return call_with_timeout(call, timeout)

    def run_action(self, task: ExecutionTask, task_def: TaskDefinition) -> ToolResult:
        """执行单个动作，处理超时与不确定态。"""
        action = task.decided_action
        tool_name, spec = self._resolve_tool(task_def, action)
        params = json.loads(task.action_params or "{}")

        # 参数强校验：模型可能填错类型，进门处拦住
        try:
            params = tool_registry.validate_params(spec, params)
        except Exception as exc:  # noqa: BLE001
            self.execution.add_step(
                task, "execute", tool_name, params, str(exc), "failed", f"参数校验失败: {exc}"
            )
            raise

        ctx = ToolContext(
            db=self.db,
            task_no=task.task_no,
            task_type=task.task_type,
            trigger_ref=task.trigger_ref,
        )

        start = time.time()
        try:
            result = self._invoke(spec, params, ctx)
            elapsed = int((time.time() - start) * 1000)
            if not isinstance(result, ToolResult):
                result = ToolResult(data={"raw": result})
            self.execution.add_step(
                task,
                "execute",
                tool_name,
                params,
                result.model_dump(),
                "success" if result.ok else "failed",
                "" if result.ok else result.message,
                elapsed,
            )
            return result
        except TimeoutError as exc:
            # 不确定态：可能已产生副作用。绝不盲重试，先反查。
            elapsed = int((time.time() - start) * 1000)
            self.execution.add_step(
                task, "execute", tool_name, params, "", "unknown", f"执行超时: {exc}", elapsed
            )
            found = lookup_by_receipt(self.db, tool_name, task.task_no)
            if found:
                self.execution.add_step(
                    task, "execute", tool_name, params, found, "success", "超时反查命中，按成功处理"
                )
                return ToolResult(ok=True, data=found, receipt=found.get("receipt", ""))
            return ToolResult(
                ok=False, uncertain=True, message="执行超时且反查未命中，需人工核实"
            )
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.time() - start) * 1000)
            self.execution.add_step(
                task, "execute", tool_name, params, "", "failed", str(exc), elapsed
            )
            # 异常也要反查：有些异常发生在提交之后
            found = lookup_by_receipt(self.db, tool_name, task.task_no)
            if found:
                return ToolResult(ok=True, data=found, receipt=found.get("receipt", ""))
            return ToolResult(ok=False, uncertain=True, message=f"执行异常: {exc}")

    # ============================================================
    # 补偿：失败后撤销已产生的副作用（能撤的才撤）
    # ============================================================
    def compensate(self, task: ExecutionTask, task_def: TaskDefinition) -> dict[str, Any]:
        """补偿策略：只撤可逆的动作，撤不了就标记需人工。

        刻意不做「自动回滚全部前序动作」——部分成功时回滚本身会产生新风险，
        正确做法是保留已执行事实并交人工判断。
        """
        from ..models import Notification
        import json as _json

        record: dict[str, Any] = {"attempted": [], "rolled_back": [], "kept": []}
        try:
            receipt = _json.loads(task.external_receipt or "{}")
        except Exception:  # noqa: BLE001
            receipt = {}

        if task.decided_action in ("send_notification", "mark_order_compensated"):
            note_id = (receipt.get("data") or {}).get("notification_id")
            if note_id:
                note = self.db.query(Notification).filter(Notification.id == note_id).first()
                if note:
                    note.status = "revoked"
                    self.db.commit()
                    record["rolled_back"].append(f"notification:{note_id}")

        if task.decided_action == "create_ticket":
            ticket_id = (receipt.get("data") or {}).get("ticket_id")
            if ticket_id:
                # 工单可关闭（软撤销），但保留审计痕迹，不物理删除
                from ..models import ExceptionTicket

                ticket = (
                    self.db.query(ExceptionTicket)
                    .filter(ExceptionTicket.id == ticket_id)
                    .first()
                )
                if ticket:
                    ticket.status = "cancelled"
                    self.db.commit()
                    record["rolled_back"].append(f"ticket:{ticket_id}")

        if not record["rolled_back"]:
            record["kept"].append("无可撤销动作，保留现状交人工处理")

        task.compensation = json.dumps(record, ensure_ascii=False)
        self.db.commit()
        return record

    # ============================================================
    # 主流程：决策 → 闸门 → 执行 → 结果归档
    # ============================================================
    def handle_failure(self, task: ExecutionTask, task_def: TaskDefinition, reason: str) -> ExecutionTask:
        """失败处理：可补偿则补偿并降级为需人工，不可补偿也降级为需人工。"""
        try:
            self.execution.transition(task, STATUS_FAILED, note=reason)
        except StateTransitionError:
            task.status = STATUS_FAILED
            task.error_message = reason
            self.db.commit()

        try:
            self.execution.transition(task, "compensating")
            self.compensate(task, task_def)
        except StateTransitionError:
            pass

        # 无论补偿结果如何，最终都落到 needs_human：AI 不再自行重试
        try:
            self.execution.transition(task, STATUS_NEEDS_HUMAN, note=reason)
        except StateTransitionError:
            task.status = STATUS_NEEDS_HUMAN
            task.error_message = reason
            self.db.commit()
        return task

    def mark_rejected(self, task: ExecutionTask, decision: DecisionResult) -> ExecutionTask:
        if decision.kind == "no_action":
            return self.execution.transition(
                task, STATUS_REJECTED_INSUFFICIENT, note=decision.rejection_reason
            )
        target = (
            STATUS_REJECTED_ILLEGAL
            if "不在允许列表" in decision.rejection_reason
            else STATUS_REJECTED_INSUFFICIENT
        )
        return self.execution.transition(task, target, note=decision.rejection_reason)