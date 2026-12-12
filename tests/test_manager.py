"""阶段三：总控 Agent 测试 —— 意图路由、结构化汇总、执行流程可观测。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.main import app
from backend.database import Base
from backend.agents import ManagerAgent

client = TestClient(app)


def _fresh_db():
    from sqlalchemy.pool import StaticPool
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


class TestManagerAgent:
    @pytest.mark.asyncio
    async def test_01_route_finance_only(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("分析本月财务情况", save_report=False)
        assert r.plan.agents_to_call == ["finance"]
        assert r.finance is not None
        assert r.logistics is None and r.operations is None

    @pytest.mark.asyncio
    async def test_02_route_logistics_only(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("查看物流异常订单", save_report=False)
        assert "logistics" in r.plan.agents_to_call
        assert r.logistics is not None and r.finance is None

    @pytest.mark.asyncio
    async def test_03_route_operations_only(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("生成部门运营日报", save_report=False)
        assert "operations" in r.plan.agents_to_call
        assert r.operations is not None and r.finance is None

    @pytest.mark.asyncio
    async def test_04_comprehensive_all_agents(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("经营情况", save_report=False)
        assert set(r.plan.agents_to_call) == {"finance", "logistics", "operations"}
        assert r.finance and r.logistics and r.operations

    @pytest.mark.asyncio
    async def test_05_structured_summary(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("综合经营分析", save_report=False)
        assert set(r.ai_summary.model_dump().keys()) == {"summary", "risks", "suggestions"}

    @pytest.mark.asyncio
    async def test_06_node_logs_visible(self):
        """执行流程可见：node_logs 记录了 plan 和各业务节点。"""
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("经营分析", save_report=False)
        nodes = [n["node"] for n in r.raw_data["node_logs"]]
        assert "plan" in nodes and "finance" in nodes and "logistics" in nodes and "operations" in nodes

    @pytest.mark.asyncio
    async def test_07_top_issues_limited(self):
        agent = ManagerAgent(_fresh_db())
        r = await agent.run("经营分析", save_report=False)
        assert len(r.top_issues) <= 3

    @pytest.mark.asyncio
    async def test_08_api_endpoint(self):
        with TestClient(app) as c:
            resp = c.post("/api/manager/analyze", params={
                "question": "分析本月经营", "save_report": False
            })
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "plan" in data and "ai_summary" in data and data["finance"] is not None

    @pytest.mark.asyncio
    async def test_09_partial_failure_not_crash(self):
        """某个业务 Agent 失败不应导致总控崩溃（降级：记录 error 继续汇总）。"""
        from backend.core.llm_service import LLMService

        class FlakyLLM(LLMService):
            count = 0
            async def generate_json(self, system_prompt, user_prompt):
                FlakyLLM.count += 1
                # 第2次调用（财务解释）失败，其余正常
                if FlakyLLM.count == 2:
                    raise RuntimeError("财务子Agent故障")
                return await super().generate_json(system_prompt, user_prompt)

        agent = ManagerAgent(_fresh_db(), llm=FlakyLLM())
        r = await agent.run("经营分析", save_report=False)
        # 总控仍产出报告，finance 可能因失败为 None，但不抛异常
        assert r.ai_summary is not None
        assert isinstance(r.raw_data.get("errors", []), list)

    @pytest.mark.asyncio
    async def test_10_manager_logs_written(self):
        db = _fresh_db()
        agent = ManagerAgent(db)
        await agent.run("财务分析", save_report=False)
        logs = agent.log_service.list_logs("manager")
        assert any(l.tool_name == "plan" for l in logs)
        assert any(l.tool_name == "summarize" for l in logs)
