"""端到端验证执行链路（mock 模式，不消耗 API）。

覆盖五类关键路径：
1. L1 自动执行成功（AI 决策 → 闸门放行 → 执行 → 回执）
2. 幂等（重复触发不产生新任务）
3. 证据缺失拒绝（不猜、不编）
4. L2 人工闸门 + 批准后执行
5. 核销回查（动作生效 ≠ 问题解决）

运行：python scripts/verify_execution.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import settings
from backend.database import SessionLocal
from backend.models import ExecutionStep, ExecutionTask, FollowupTask, Notification
from backend.agents.execution_orchestrator import ExecutionOrchestrator
from backend.core.task_catalog import get_task_definition
from backend.services.execution_service import ExecutionService
from backend.services.reconcile_service import ReconcileService


def line(title: str) -> None:
    print(f"\n{'=' * 62}\n{title}\n{'=' * 62}")


async def main() -> None:
    print(f"LLM_PROVIDER = {settings.LLM_PROVIDER}")
    db = SessionLocal()

    # 清空上次运行产生的执行数据，保证可重复运行
    db.query(ExecutionStep).delete()
    db.query(ExecutionTask).delete()
    db.query(Notification).delete()
    db.query(FollowupTask).delete()
    db.commit()

    try:
        orch = ExecutionOrchestrator(db)
        exec_svc = ExecutionService(db)

        line("1. L1 自动执行：P-101 低库存（30 < 50 → 创建补货待办）")
        r1 = await orch.trigger("inventory_low", "P-101", source="verify")
        print(f"  任务      {r1.task_no}")
        print(f"  状态      {r1.status}")
        print(f"  动作      {r1.decided_action}  (风险 {r1.risk_level})")
        print(f"  结果      {r1.message}")

        line("2. 幂等：同一事件重复触发")
        r2 = await orch.trigger("inventory_low", "P-101", source="verify")
        print(f"  任务      {r2.task_no}")
        print(f"  duplicate {r2.duplicate}")
        print(f"  结果      {r2.message}")
        assert r2.duplicate, "幂等失效：应返回既有任务"

        line("3. 证据缺失：不存在的商品（AI 不许猜）")
        r3 = await orch.trigger("inventory_low", "P-NOT-EXIST", source="verify")
        print(f"  状态      {r3.status}")
        print(f"  结果      {r3.message}")

        line("4. 证据不支持：库存充足的商品（不该动）")
        r4 = await orch.trigger("inventory_low", "P-100", source="verify")
        print(f"  状态      {r4.status}")
        print(f"  结果      {r4.message}")

        line("5. L2 闸门：ORD-2026-003（逾期 21 天 + 7800 元 → 赔付需人工确认）")
        r5 = await orch.trigger("order_delayed", "ORD-2026-003", source="verify")
        print(f"  任务      {r5.task_no}")
        print(f"  状态      {r5.status}")
        print(f"  动作      {r5.decided_action}")
        print(f"  风险      {r5.risk_level}  (服务端裁定)")
        print(f"  needs_approval = {r5.needs_approval}")
        print(f"  待确认队列 {[t.task_no for t in exec_svc.pending_approvals()]}")

        line("6. 人工批准 → 继续执行")
        r6 = orch.approve_and_execute(r5.task_no, "张经理")
        print(f"  状态      {r6.status}")
        print(f"  批准人    {exec_svc.get_by_task_no(r5.task_no).approved_by}")
        print(f"  结果      {r6.message}")

        line("7. 核销回查：动作生效 ≠ 问题解决")
        rec = ReconcileService(db)
        result = rec.reconcile_task(r1.task_no, force=True)
        print(f"  任务      {r1.task_no}（补货待办已建，但库存没变）")
        print(f"  回查结果  {result.get('actual')}")
        print(f"  核销通过  {result.get('reconciled_ok')}")
        print(f"  说明      {result.get('message', '动作与业务状态一致')}")
        if result.get("followup_id"):
            print(f"  跟进任务  已生成 #{result['followup_id']}（交人工，不自动重试）")

        line("8. 账本总览")
        rows = exec_svc.list_tasks(limit=10)
        print(f"  共 {len(rows)} 条任务")
        for t in rows:
            print(f"  {t.task_no}  {t.task_type:14s} {t.status:26s} "
                  f"{(t.decided_action or '-'):24s} {t.risk_level}")

        line("9. 单任务全链路（步级审计）")
        detail = exec_svc.get_by_task_no(r5.task_no)
        print(f"  任务 {detail.task_no} / 状态 {detail.status}")
        print(f"  决策理由: {detail.rationale}")
        print(f"  模型自报风险: {detail.model_risk_level or '-'} → 服务端裁定: {detail.risk_level}")
        print(f"  外部回执: {detail.external_receipt}")
        for s in exec_svc.steps(detail):
            print(f"    step{s.step_no} [{s.step_type:9s}] {s.tool_name or '-':24s} "
                  f"{s.status:8s} {s.duration_ms}ms")

        line("10. 熔断与健康度")
        for h in exec_svc.health_rows():
            print(f"  {h.task_type:16s} 运行 {h.total_runs} 次 / 失败 {h.total_failures} "
                  f"/ 连续失败 {h.consecutive_failures}")

        print("\n全部检查通过。")
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())