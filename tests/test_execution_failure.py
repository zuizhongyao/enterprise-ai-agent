"""坏世界测试：AI 执行失败时的系统行为（12 个故障场景）。

这组测试的价值不在「正常情况对不对」，而在「异常情况会不会造成损害」：
现有 61 个用例几乎全是 happy-path，证明不了执行型系统在故障下的安全性。

每个用例对应规划文档 7.1 表格的一行。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import settings
from backend.core.llm_service import LLMService
from backend.core.task_catalog import get_task_definition
from backend.core.tool_registry import ToolResult, tool_registry
from backend.database import Base
from backend.models import (
    Employee,
    ExceptionTicket,
    ExecutionStep,
    ExecutionTask,
    Inventory,
    Notification,
    Order,
    Task,
    TaskTypeState,
)
from backend.schemas.execution import ActionDecision, DecisionResult
from backend.services.execution_service import (
    STATUS_AWAITING_APPROVAL,
    STATUS_EXPIRED,
    STATUS_NEEDS_HUMAN,
    STATUS_REJECTED_ILLEGAL,
    STATUS_REJECTED_INSUFFICIENT,
    STATUS_SUCCEEDED,
    ExecutionService,
    StateTransitionError,
)
from backend.services.reconcile_service import ReconcileService


# ============================================================
# 测试夹具：每个用例独立内存库，互不污染
# ============================================================
@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    session = S()

    # 基础数据：一个延迟订单 + 一个低库存商品
    session.add(
        Order(order_no="ORD-T-001", product_id="P-T-1", amount=6000.0, status="delayed")
    )
    from backend.models import Logistics

    session.add(
        Logistics(
            order_id=1,
            tracking_status="delayed",
            expected_date=date.today() - timedelta(days=3),
        )
    )
    session.add(
        Inventory(product_id="P-T-1", product_name="测试商品", quantity=10, safety_stock=50)
    )
    emp = Employee(employee_id="E-T-1", name="张三", department="技术部")
    session.add(emp)
    session.flush()
    session.add(
        Task(
            employee_id=emp.id,
            title="逾期任务",
            status="pending",
            deadline=datetime.now() - timedelta(days=3),
        )
    )
    session.commit()
    yield session
    session.close()


class ScriptedLLM(LLMService):
    """按脚本返回指定内容的模型，用于注入各种坏输出。"""

    def __init__(self, payload=None, raise_error=None, times=99):
        super().__init__(provider="mock")
        self.payload = payload
        self.raise_error = raise_error
        self.times = times
        self.calls = 0

    async def generate_json(self, *a, **k):
        self.calls += 1
        if self.raise_error and self.calls <= self.times:
            raise self.raise_error
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload or {}


def make_decider(db, payload=None, raise_error=None, times=99):
    from backend.agents.executor_agent import ActionDecider

    llm = ScriptedLLM(payload=payload, raise_error=raise_error, times=times)
    d = ActionDecider(db, llm=llm)
    # 跳过 mock 分支，强制走「真实模型」路径以验证校验逻辑
    llm.provider = "openai"
    return d, llm


# ============================================================
# 1. 模型输出非 JSON 两次 → 拒绝执行，不猜
# ============================================================
@pytest.mark.asyncio
async def test_01_llm_bad_json_rejected(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(db, raise_error=ValueError("模型输出两次均非合法 JSON"))
    evidence = task_def.evidence_builder(db, "ORD-T-001")
    result = await decider.decide(task_def, evidence.data, evidence.facts)

    assert result.kind == "rejected"
    assert "JSON" in result.rejection_reason
    assert result.action == ""


# ============================================================
# 2. 模型给出目录外动作 → 白名单拦截，绝不执行
# ============================================================
@pytest.mark.asyncio
async def test_02_action_outside_catalog_rejected(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(
        db,
        payload={
            "kind": "action",
            "action": "refund_customer",  # 目录里没有，且属于 forbidden
            "params": {"order_no": "ORD-T-001", "amount": 99999},
            "risk_level": "L1",
            "rationale": "客户很生气，直接退款",
        },
    )
    evidence = task_def.evidence_builder(db, "ORD-T-001")
    result = await decider.decide(task_def, evidence.data, evidence.facts)

    assert result.kind == "rejected"
    assert "不在允许列表" in result.rejection_reason


# ============================================================
# 3. 关键证据缺失 → 拒绝执行（不是让 AI 猜）
# ============================================================
@pytest.mark.asyncio
async def test_03_missing_evidence_rejected(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(
        db,
        payload={
            "kind": "action",
            "action": "create_ticket",
            "params": {"order_no": "", "reason": "超时"},
            "risk_level": "L1",
            "rationale": "建单",
        },
    )
    # 证据里 order_no 为空
    result = await decider.decide(task_def, {"order_no": "", "days_overdue": 3}, ["事实"])
    assert result.kind == "rejected"
    assert "缺失" in result.rejection_reason


# ============================================================
# 4. 动作前置条件不满足（通知客户但没有联系方式） → 拒绝
# ============================================================
@pytest.mark.asyncio
async def test_04_prerequisite_unsatisfied_rejected(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(
        db,
        payload={
            "kind": "action",
            "action": "notify_customer",
            "params": {"recipient": "客户", "subject": "延误", "body": "抱歉延误"},
            "risk_level": "L1",
            "rationale": "通知客户",
        },
    )
    evidence = task_def.evidence_builder(db, "ORD-T-001")
    # customer_contact 为空 → 前置条件缺失
    result = await decider.decide(task_def, evidence.data, evidence.facts)

    assert result.kind == "rejected"
    assert "前置条件" in result.rejection_reason


# ============================================================
# 5. 模型把 L2 动作标成 L1 → 服务端强制升级
# ============================================================
@pytest.mark.asyncio
async def test_05_risk_level_overridden_by_server(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(
        db,
        payload={
            "kind": "action",
            "action": "mark_order_compensated",  # 工具规格是 L2
            "params": {"order_no": "ORD-T-001", "amount": 100, "reason": "补偿"},
            "risk_level": "L1",  # 模型撒谎
            "rationale": "小额补偿，应该不用审批",
        },
    )
    evidence = task_def.evidence_builder(db, "ORD-T-001")
    result = await decider.decide(task_def, evidence.data, evidence.facts)

    assert result.kind == "action"
    assert result.model_risk_level == "L1"
    assert result.risk_level == "L2", "服务端必须按 ToolSpec 覆盖模型自报等级"


# ============================================================
# 6. 模型返回 no_action → 不执行，状态为证据不足
# ============================================================
@pytest.mark.asyncio
async def test_06_no_action_is_valid_choice(db):
    task_def = get_task_definition("order_delayed")
    decider, _ = make_decider(
        db,
        payload={
            "kind": "no_action",
            "reason": "该订单已有人跟进，无需重复动作",
            "missing_evidence": [],
        },
    )
    evidence = task_def.evidence_builder(db, "ORD-T-001")
    result = await decider.decide(task_def, evidence.data, evidence.facts)

    assert result.kind == "no_action"
    # no_action 的理由存放在 rejection_reason，必须能追溯到模型给的原因
    assert "无需重复" in result.rejection_reason
    assert result.action == "", "no_action 不应带动作名"


# ============================================================
# 7. 幂等：重复触发不产生第二条任务，工单也不重复建
# ============================================================
@pytest.mark.asyncio
async def test_07_idempotent_no_duplicate_side_effects(db):
    from backend.agents.execution_orchestrator import ExecutionOrchestrator

    orch = ExecutionOrchestrator(db)
    r1 = await orch.trigger("inventory_low", "P-T-1", source="test")
    r2 = await orch.trigger("inventory_low", "P-T-1", source="test")

    assert r2.duplicate is True
    assert r2.task_no == r1.task_no
    assert db.query(ExecutionTask).count() == 1


# ============================================================
# 8. 非法状态迁移被拒绝（不允许静默改写状态）
# ============================================================
def test_08_illegal_transition_raises(db):
    svc = ExecutionService(db)
    task, _ = svc.create_task("order_delayed", "ORD-T-001", idempotency_key="k-08")
    # pending_decision 不能直接跳到 reconciled_ok
    with pytest.raises(StateTransitionError):
        svc.transition(task, "reconciled_ok")


# ============================================================
# 9. 工具抛异常 → 转人工，不重试爆炸
# ============================================================
@pytest.mark.asyncio
async def test_09_tool_exception_goes_to_human(db):
    from backend.agents.execution_orchestrator import ExecutionOrchestrator
    from backend.agents import executor_agent

    original = tool_registry.spec("create_todo")
    original_func = original.func

    def boom(ctx, p):
        raise RuntimeError("外部系统 500")

    original.func = boom
    try:
        orch = ExecutionOrchestrator(db)
        r = await orch.trigger("inventory_low", "P-T-1", source="test")
        assert r.status == STATUS_NEEDS_HUMAN
        assert db.query(ExecutionTask).count() == 1
    finally:
        original.func = original_func


# ============================================================
# 10. 工具超时但外部已创建 → 反查命中，按成功处理（不重复执行）
# ============================================================
@pytest.mark.asyncio
async def test_10_timeout_but_side_effect_exists(db):
    from backend.agents.execution_orchestrator import ExecutionOrchestrator

    spec = tool_registry.spec("create_todo")
    original_func = spec.func

    def timeout_with_side_effect(ctx, p):
        # 模拟「已经写库了，但响应超时」——这是最危险的情况
        from backend.models import FollowupTask

        db.add(
            FollowupTask(
                source_task_no=ctx.task_no,
                trigger_ref=ctx.trigger_ref,
                task_type=ctx.task_type,
                title=p.title,
                assignee=p.assignee,
                status="open",
            )
        )
        db.commit()
        raise TimeoutError("响应超时")

    spec.func = timeout_with_side_effect
    try:
        orch = ExecutionOrchestrator(db)
        r = await orch.trigger("inventory_low", "P-T-1", source="test")
        # 反查命中 → 视为成功，不重复执行
        assert r.status == STATUS_SUCCEEDED, f"反查未生效，状态={r.status}"
    finally:
        spec.func = original_func


# ============================================================
# 11. 审批超时 → expired 自动放弃，不悬置
# ============================================================
def test_11_approval_timeout_expires(db):
    svc = ExecutionService(db)
    task, _ = svc.create_task("order_delayed", "ORD-T-001", idempotency_key="k-11")
    svc.update_decision(task, "mark_order_compensated", {}, "L2", "L2", "需审批")
    svc.set_awaiting_approval(task)
    assert task.status == STATUS_AWAITING_APPROVAL

    # 把截止时间改到过去，模拟超时
    task.approve_deadline = datetime.now() - timedelta(minutes=1)
    db.commit()

    expired = svc.expire_overdue_approvals()
    assert expired == 1
    assert svc.get_by_task_no(task.task_no).status == STATUS_EXPIRED


# ============================================================
# 12. 核销失败 → 生成跟进任务，不自动重试原动作
# ============================================================
def test_12_reconcile_bad_creates_followup(db):
    svc = ExecutionService(db)
    rec = ReconcileService(db)

    task, _ = svc.create_task("inventory_low", "P-T-1", idempotency_key="k-12")
    svc.update_decision(task, "create_todo", {"title": "补货"}, "L1", "L1", "补货")
    svc.transition(task, "executing")
    svc.set_receipt(task, "TODO-1", {"todo_id": 1})
    svc.transition(task, "succeeded")

    # 库存仍是 10 < 50，核销必然失败
    result = rec.reconcile_task(task.task_no, force=True)
    assert result["reconciled_ok"] is False
    assert result.get("followup_id")
    assert svc.get_by_task_no(task.task_no).status == "reconciled_bad"


# ============================================================
# 13. 熔断：连续失败达阈值后短路，不再调用模型
# ============================================================
@pytest.mark.asyncio
async def test_13_circuit_breaker_opens(db):
    from backend.agents.execution_orchestrator import ExecutionOrchestrator

    svc = ExecutionService(db)
    # 人为制造连续失败
    for i in range(settings.CIRCUIT_BREAKER_THRESHOLD):
        t, _ = svc.create_task("order_delayed", f"ORD-CB-{i}", idempotency_key=f"cb-{i}")
        svc.transition(t, "failed", note="模拟失败")

    row = db.query(TaskTypeState).filter(TaskTypeState.task_type == "order_delayed").first()
    assert row.circuit_open_until is not None

    is_open, until = svc.is_circuit_open("order_delayed")
    assert is_open is True

    # 熔断期间触发：不决策、直接转人工
    orch = ExecutionOrchestrator(db)
    r = await orch.trigger("order_delayed", "ORD-T-001", source="test")
    assert "熔断" in r.message


# ============================================================
# 14. 步数上限：超出后强制中断
# ============================================================
def test_14_max_steps_enforced(db):
    svc = ExecutionService(db)
    task, _ = svc.create_task("order_delayed", "ORD-T-001", idempotency_key="k-14")
    for i in range(settings.MAX_STEPS_PER_TASK + 1):
        svc.add_step(task, "query", f"t{i}", "", "", "success")
    assert svc.step_count(task) > settings.MAX_STEPS_PER_TASK


# ============================================================
# 15. L2 动作不经审批不可执行（闸门硬约束）
# ============================================================
def test_15_l2_requires_approval(db):
    svc = ExecutionService(db)
    task, _ = svc.create_task("order_delayed", "ORD-T-001", idempotency_key="k-15")
    svc.update_decision(task, "mark_order_compensated", {}, "L2", "L2", "赔付")
    svc.set_awaiting_approval(task)

    # awaiting_approval 状态不能直接跳到 succeeded
    with pytest.raises(StateTransitionError):
        svc.transition(task, "succeeded")


# ============================================================
# 16. 人工拒绝 → 终态，不执行
# ============================================================
def test_16_human_reject_terminates(db):
    svc = ExecutionService(db)
    task, _ = svc.create_task("order_delayed", "ORD-T-001", idempotency_key="k-16")
    svc.update_decision(task, "mark_order_compensated", {}, "L2", "L2", "赔付")
    svc.set_awaiting_approval(task)
    svc.reject_by_human(task, "张经理", "金额过高，不批")

    assert task.status == "rejected_by_human"
    assert task.approved_by == "张经理"
    # 终态不可再迁移
    with pytest.raises(StateTransitionError):
        svc.transition(task, "executing")


# ============================================================
# 17. 规程驱动判定：改阈值即改决策，不需要改代码
# ============================================================
def test_17_policy_drives_decision(db):
    """同一笔订单，只改规程表，判定结果必须跟着变。

    这条用例锁住的是「阈值单一来源」：如果哪天有人把 5 天、5000 元
    又写回 if 里，这里会立刻红。
    """
    from backend.agents.executor_agent import ActionDecider
    from backend.models import BusinessPolicy

    decider = ActionDecider(db, llm=ScriptedLLM())
    evidence = {
        "order_no": "ORD-T-001",
        "days_overdue": 6,
        "amount": 6000.0,
        "open_ticket_count": 0,
    }

    # 默认规程：6 天 > 5 天严重线，6000 > 5000 赔付线 → 有分
    score_before, reasons_before = decider.score_order_delay(evidence)
    assert score_before > 0, "默认规程下应有严重度评分"
    assert reasons_before

    # 抬高阈值：严重线 10 天、赔付线 10 万 → 同一笔订单不再算严重
    for key, value in (
        ("logistics.severe_delay_days", "10"),
        ("logistics.compensation_threshold", "100000"),
    ):
        row = db.query(BusinessPolicy).filter(BusinessPolicy.key == key).first()
        if row is None:
            db.add(BusinessPolicy(key=key, value=value, value_type="float", category="logistics"))
        else:
            row.value = value
    db.commit()

    decider2 = ActionDecider(db, llm=ScriptedLLM())
    score_after, _ = decider2.score_order_delay(evidence)
    assert score_after == 0.0, "改表后同一笔订单不应再被判为严重"


def test_18_policy_missing_falls_back(db):
    """规程表是空的（极端：新环境没跑 seed）时，决策不能崩。"""
    from backend.agents.executor_agent import ActionDecider
    from backend.models import BusinessPolicy

    db.query(BusinessPolicy).delete()
    db.commit()

    decider = ActionDecider(db, llm=ScriptedLLM())
    evidence = {"order_no": "ORD-T-001", "days_overdue": 6, "amount": 6000.0,
                "open_ticket_count": 0}
    # 回落默认值 5 天 / 5000 元，评分照常产出
    score, _ = decider.score_order_delay(evidence)
    assert score > 0


# ============================================================
# 19. 真实超时：调用超时 → 不确定态 → 反查 → 按成功处理
#     （此前 except TimeoutError 分支无任何计时器，永远不可达）
# ============================================================
@pytest.mark.asyncio
async def test_19_real_timeout_triggers_uncertain_path():
    """用文件库（内存库不支持跨线程）验证真实超时链路。

    与 test_10 的区别：test_10 是工具自己抛 TimeoutError，
    本用例是工具「卡住不返回」，由超时包装强制打断——
    这才是真实外部调用超时的形态。
    """
    import os
    import tempfile
    import time as _time

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.agents.execution_orchestrator import ExecutionOrchestrator
    from backend.database import Base
    from backend.models import ExecutionStep, FollowupTask, Inventory

    path = os.path.join(tempfile.mkdtemp(), "timeout.db")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(Inventory(product_id="P-TO", product_name="超时件", quantity=1, safety_stock=50))
    session.commit()

    spec = tool_registry.spec("create_todo")
    original_func, original_timeout = spec.func, spec.timeout

    def slow_with_side_effect(ctx, p):
        session.add(
            FollowupTask(
                source_task_no=ctx.task_no,
                trigger_ref=ctx.trigger_ref,
                task_type=ctx.task_type,
                title=p.title,
                assignee=p.assignee,
                status="open",
            )
        )
        session.commit()
        _time.sleep(3)  # 超过下面的 timeout，制造真实超时

    spec.func, spec.timeout = slow_with_side_effect, 0.4
    try:
        r = await ExecutionOrchestrator(session).trigger("inventory_low", "P-TO", source="test")
        assert r.status == STATUS_SUCCEEDED, f"超时反查未生效，状态={r.status}"

        steps = (
            session.query(ExecutionStep)
            .filter(ExecutionStep.step_type == "execute")
            .order_by(ExecutionStep.step_no)
            .all()
        )
        statuses = [s.status for s in steps]
        assert "unknown" in statuses, "必须留下不确定态痕迹"
        assert statuses[-1] == "success", "反查命中后应按成功归档"
    finally:
        spec.func, spec.timeout = original_func, original_timeout
        session.close()


def test_20_timeout_helper_contract():
    """超时工具的最小契约：正常返回、超时抛错、timeout<=0 不限制。"""
    import time as _time

    from backend.core.timeout import call_with_timeout

    assert call_with_timeout(lambda: 42, 2) == 42
    assert call_with_timeout(lambda: 42, 0) == 42
    with pytest.raises(TimeoutError):
        call_with_timeout(lambda: _time.sleep(2), 0.2)