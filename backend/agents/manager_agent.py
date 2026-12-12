"""总控 Agent（Manager Agent）—— 项目核心亮点。

用 LangGraph 管理状态、节点和执行流程，明确每个业务 Agent 的输入输出与调用权限。
不做「Agent 之间互相聊天」的演示：总控拿到结构化结果后再汇总。

流程：用户输入 → 意图识别/任务规划 → 路由调用业务 Agent(并行/按需) → 综合报告生成 → 入库
"""
import time
from typing import Any, TypedDict

from langgraph.graph import StateGraph, END
from sqlalchemy.orm import Session

from ..core.llm_service import LLMService
from ..schemas.common import AIAnalysis
from ..schemas.manager import ManagerPlan, ComprehensiveReport
from ..services.report_service import AgentLogService, ReportService
from .finance_agent import FinanceAgent
from .logistics_agent import LogisticsAgent
from .operations_agent import OperationsAgent


# ---------- LangGraph 状态定义 ----------
class ManagerState(TypedDict, total=False):
    question: str
    plan: dict[str, Any]
    finance: dict[str, Any] | None
    logistics: dict[str, Any] | None
    operations: dict[str, Any] | None
    ai_summary: dict[str, Any]
    top_issues: list[str]
    errors: list[str]
    node_logs: list[dict[str, Any]]


class ManagerAgent:
    agent_name = "manager"

    def __init__(self, db: Session, llm: LLMService | None = None):
        self.db = db
        self.llm = llm or LLMService()
        self.log_service = AgentLogService(db)
        self.graph = self._build_graph()

    # ---------- 意图识别（确定性规则，不让 AI 猜） ----------
    def _plan(self, state: ManagerState) -> dict:
        q = state["question"]
        # 综合信号词：出现则视为全局经营分析问题，调用全部业务 Agent
        comprehensive = any(
            k in q for k in ["经营", "综合", "整体", "全面", "公司", "概况", "总览", "全局"]
        )
        agents: list[str] = []
        if comprehensive:
            agents = ["finance", "logistics", "operations"]
        else:
            if any(k in q for k in ["财务", "收入", "成本", "利润", "报表", "营收", "支出"]):
                agents.append("finance")
            if any(k in q for k in ["物流", "订单", "库存", "延迟", "发货", "异常", "配送"]):
                agents.append("logistics")
            if any(k in q for k in ["运营", "任务", "部门", "完成率", "日报", "员工", "绩效"]):
                agents.append("operations")
            if not agents:
                agents = ["finance", "logistics", "operations"]  # 无法识别时默认全调

        plan = ManagerPlan(
            intent="综合经营分析" if len(agents) > 1 else f"{agents[0]}专项分析",
            agents_to_call=agents,
            reasoning="基于用户问题关键词识别意图，按权限路由到对应业务 Agent",
        )
        self._log("plan", q, str(plan.model_dump()), "success")
        return {
            "plan": plan.model_dump(),
            "node_logs": state.get("node_logs", []) + [
                {"node": "plan", "detail": plan.intent, "agents": agents}
            ],
        }

    # ---------- 各业务节点：调用 Agent，输出结构化结果 ----------
    async def _call_finance(self, state: ManagerState) -> dict:
        start = time.time()
        try:
            result = await FinanceAgent(self.db, self.llm).analyze(state["question"])
            self._log("finance_agent", "总控调用", result.metrics.model_dump(), "success", start)
            return {
                "finance": result.model_dump(),
                "node_logs": state.get("node_logs", []) + [
                    {"node": "finance", "detail": f"收入{result.metrics.revenue} / 利润{result.metrics.profit}"}
                ],
            }
        except Exception as exc:  # noqa: BLE001
            return self._node_error(state, "finance", exc)

    async def _call_logistics(self, state: ManagerState) -> dict:
        start = time.time()
        try:
            result = await LogisticsAgent(self.db, self.llm).analyze(
                state["question"], auto_create_tickets=True
            )
            self._log("logistics_agent", "总控调用", {"orders": result.total_orders}, "success", start)
            return {
                "logistics": result.model_dump(),
                "node_logs": state.get("node_logs", []) + [
                    {"node": "logistics", "detail": f"订单{result.total_orders} / 延迟{len(result.delayed_orders)}"}
                ],
            }
        except Exception as exc:  # noqa: BLE001
            return self._node_error(state, "logistics", exc)

    async def _call_operations(self, state: ManagerState) -> dict:
        start = time.time()
        try:
            result = await OperationsAgent(self.db, self.llm).analyze(state["question"])
            self._log("operations_agent", "总控调用", {"tasks": result.total_tasks}, "success", start)
            return {
                "operations": result.model_dump(),
                "node_logs": state.get("node_logs", []) + [
                    {"node": "operations", "detail": f"任务{result.total_tasks} / 完成率{result.completion_rate}%"}
                ],
            }
        except Exception as exc:  # noqa: BLE001
            return self._node_error(state, "operations", exc)

    def _node_error(self, state: ManagerState, node: str, exc: Exception) -> dict:
        self._log(node, "总控调用", str(exc), "failed")
        return {
            "errors": state.get("errors", []) + [f"{node}: {exc}"],
            "node_logs": state.get("node_logs", []) + [{"node": node, "detail": f"失败: {exc}"}],
        }

    # ---------- 路由：按 plan 决定调用哪些节点 ----------
    def _route(self, state: ManagerState) -> str:
        # LangGraph 条件边一次只返回一条边，这里用「依次调用」策略：
        # 根据 plan 中是否包含某 Agent，决定下一节点；每个节点执行后再回到 router。
        # node_logs 里记录的是不带前缀的 agent 名（finance/logistics/operations）。
        called = {n.get("node") for n in state.get("node_logs", [])}
        for agent in state["plan"].get("agents_to_call", []):
            if agent not in called:
                return f"call_{agent}"
        return "summarize"

    # ---------- 综合报告生成 ----------
    async def _summarize(self, state: ManagerState) -> dict:
        data = {
            "finance": state.get("finance"),
            "logistics": state.get("logistics"),
            "operations": state.get("operations"),
            "errors": state.get("errors", []),
        }
        system_prompt = (
            "你是企业总控分析助手。综合财务、物流、运营三个模块的结构化数据，"
            "生成面向管理者的综合经营分析。\n"
            "输出严格 JSON：{\"summary\": str, \"risks\": [str], \"suggestions\": [str]}。\n"
            "只引用数据中的事实，不编造数字。指出最需要优先解决的问题。"
        )
        ai_raw = await self.llm.generate_json(
            system_prompt, f"用户问题：{state['question']}\n\n各模块数据：{data}"
        )
        ai = AIAnalysis(**ai_raw)

        # 从各模块风险中提取优先问题（确定性，不依赖 AI 排序）
        top_issues: list[str] = []
        for key in ("finance", "logistics", "operations"):
            module = state.get(key)
            if module and module.get("ai_analysis", {}).get("risks"):
                top_issues.append(f"[{key}] {module['ai_analysis']['risks'][0]}")
        top_issues = top_issues[:3]

        self._log("summarize", state["question"], str(top_issues), "success")
        return {"ai_summary": ai.model_dump(), "top_issues": top_issues}

    # ---------- 构建 LangGraph ----------
    def _build_graph(self):
        # 节点名不得与状态 key 同名（LangGraph 限制），故用带前缀的名字。
        workflow = StateGraph(ManagerState)
        workflow.add_node("plan_task", self._plan)
        workflow.add_node("call_finance", self._call_finance)
        workflow.add_node("call_logistics", self._call_logistics)
        workflow.add_node("call_operations", self._call_operations)
        workflow.add_node("summarize_report", self._summarize)

        route_map = {
            "call_finance": "call_finance",
            "call_logistics": "call_logistics",
            "call_operations": "call_operations",
            "summarize": "summarize_report",
        }
        workflow.set_entry_point("plan_task")
        workflow.add_conditional_edges("plan_task", self._route, route_map)
        # 每个业务节点执行后回到 router，直到全部调用完成
        for node in ("call_finance", "call_logistics", "call_operations"):
            workflow.add_conditional_edges(node, self._route, route_map)
        workflow.add_edge("summarize_report", END)
        return workflow.compile()

    def _log(self, tool_name: str, user_input: str, result: str, status: str, start: float | None = None) -> None:
        try:
            self.log_service.log(
                agent_name="manager",
                user_input=user_input,
                tool_name=tool_name,
                tool_arguments="",
                tool_result=result[:2000],
                execution_status=status,
                execution_time=round(time.time() - start, 3) if start else 0.0,
            )
        except Exception:  # noqa: BLE001
            pass

    # ---------- 对外入口 ----------
    async def run(self, question: str, save_report: bool = True) -> ComprehensiveReport:
        initial: ManagerState = {
            "question": question, "node_logs": [], "errors": [],
            "finance": None, "logistics": None, "operations": None,
        }
        final = await self.graph.ainvoke(initial)

        from ..schemas.business import FinanceResult, LogisticsResult, OperationsResult
        from ..schemas.manager import ManagerPlan

        report = ComprehensiveReport(
            question=question,
            plan=ManagerPlan(**final["plan"]),
            finance=FinanceResult(**final["finance"]) if final.get("finance") else None,
            logistics=LogisticsResult(**final["logistics"]) if final.get("logistics") else None,
            operations=OperationsResult(**final["operations"]) if final.get("operations") else None,
            ai_summary=AIAnalysis(**final["ai_summary"]),
            top_issues=final.get("top_issues", []),
            raw_data={"node_logs": final.get("node_logs", []), "errors": final.get("errors", [])},
        )
        if save_report:
            ReportService(self.db).save_structured_report(
                "manager", "综合经营分析报告", report.model_dump(), agent_name="manager"
            )
        return report
