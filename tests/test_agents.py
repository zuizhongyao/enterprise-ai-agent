"""阶段二：三个业务 Agent 测试（每个 ≥10 场景维度）。

覆盖：正常、缺参、空数据、异常数据、模型失败、结构校验、日志。
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from backend.database import Base
from backend.main import app
from backend.models import FinanceRecord, Order, Inventory, Employee, Task
from backend.agents import FinanceAgent, LogisticsAgent, OperationsAgent
from backend.services.finance_service import FinanceService
from backend.services.logistics_service import LogisticsService
from backend.services.operations_service import OperationsService

client = TestClient(app)


# ---------- 财务 Agent（10 场景） ----------
class TestFinanceAgent:
    def test_01_metrics_normal(self):
        svc = FinanceService.__new__(FinanceService)
        recs = [
            FinanceRecord(date="2026-01-01", category="销售", amount=100, type="income"),
            FinanceRecord(date="2026-01-02", category="成本", amount=30, type="expense"),
        ]
        m = svc.calculate_metrics(recs)
        assert m.revenue == 100 and m.expense == 30 and m.profit == 70

    def test_02_metrics_empty(self):
        svc = FinanceService.__new__(FinanceService)
        m = svc.calculate_metrics([])
        assert m.revenue == 0 and m.profit == 0 and m.record_count == 0

    def test_03_negative_amount(self):
        svc = FinanceService.__new__(FinanceService)
        recs = [FinanceRecord(date="2026-01-01", category="退款", amount=-50, type="expense")]
        assert svc.calculate_metrics(recs).expense == -50

    def test_04_category_breakdown(self):
        svc = FinanceService.__new__(FinanceService)
        recs = [
            FinanceRecord(date="2026-01-01", category="销售", amount=100, type="income"),
            FinanceRecord(date="2026-01-02", category="销售", amount=50, type="income"),
        ]
        assert svc.category_breakdown(recs)["销售"] == 150

    def test_05_parse_excel_missing_columns(self):
        import io
        import pandas as pd
        buf = io.BytesIO()
        pd.DataFrame({"foo": [1]}).to_excel(buf, index=False)
        recs, errors = FinanceService.parse_excel(buf.getvalue())
        assert recs == [] and any("缺少必需列" in e for e in errors)

    def test_06_parse_excel_type_normalization(self):
        import io
        import pandas as pd
        from datetime import date as D
        buf = io.BytesIO()
        pd.DataFrame({
            "date": [D(2026, 1, 1), D(2026, 1, 2)],
            "category": ["销售", "成本"],
            "amount": [100, 30],
            "type": ["收入", "支出"],
        }).to_excel(buf, index=False)
        recs, errors = FinanceService.parse_excel(buf.getvalue())
        assert len(recs) == 2 and recs[0]["type"] == "income" and recs[1]["type"] == "expense"

    @pytest.mark.asyncio
    async def test_07_agent_analyze_normal(self):
        with TestClient(app) as c:
            r = c.post("/api/finance/analyze", params={"question": "本月财务如何", "save_report": False})
        assert r.status_code == 200
        data = r.json()["data"]
        assert "metrics" in data and "ai_analysis" in data
        assert set(data["ai_analysis"].keys()) == {"summary", "risks", "suggestions"}

    @pytest.mark.asyncio
    async def test_08_agent_analyze_date_filter(self):
        with TestClient(app) as c:
            r = c.post("/api/finance/analyze", params={
                "question": "分析", "start_date": "2099-01-01", "save_report": False
            })
        assert r.status_code == 200
        assert r.json()["data"]["metrics"]["record_count"] == 0

    @pytest.mark.asyncio
    async def test_09_agent_log_written(self):
        with TestClient(app) as c:
            c.post("/api/finance/analyze", params={"question": "写日志测试", "save_report": False})
            logs = c.get("/api/agent-logs", params={"agent_name": "finance"}).json()["data"]
        assert any(l["tool_name"] == "get_financial_metrics" for l in logs)

    @pytest.mark.asyncio
    async def test_10_model_failure_logged(self):
        from datetime import date as D
        from backend.core.llm_service import LLMService

        class BrokenLLM(LLMService):
            async def generate_json(self, *a, **k):
                raise RuntimeError("mock 模型故障")

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        S = sessionmaker(bind=engine)
        db = S()
        db.add(FinanceRecord(date=D(2026, 1, 1), category="x", amount=1, type="income"))
        db.commit()
        agent = FinanceAgent(db, llm=BrokenLLM())
        with pytest.raises(RuntimeError):
            await agent.analyze("测试故障")
        logs = agent.log_service.list_logs("finance")
        assert logs and logs[0].execution_status == "failed"
        assert "模型故障" in logs[0].error_message
        db.close()


# ---------- 物流 Agent（10 场景） ----------
class TestLogisticsAgent:
    def _svc(self):
        return LogisticsService.__new__(LogisticsService)

    @pytest.mark.asyncio
    async def test_01_status_counts(self):
        with TestClient(app) as c:
            r = c.get("/api/logistics/orders")
        assert r.status_code == 200 and len(r.json()["data"]) >= 5

    @pytest.mark.asyncio
    async def test_02_detect_delayed(self):
        with TestClient(app) as c:
            r = c.get("/api/logistics/delayed")
        assert r.status_code == 200
        assert any(d["order_no"] == "ORD-2026-003" for d in r.json()["data"])

    @pytest.mark.asyncio
    async def test_03_low_stock(self):
        with TestClient(app) as c:
            r = c.get("/api/logistics/low-stock")
        assert any(p["product_id"] == "P-104" for p in r.json()["data"])

    @pytest.mark.asyncio
    async def test_04_analyze_normal(self):
        with TestClient(app) as c:
            r = c.post("/api/logistics/analyze", params={"question": "物流情况", "save_report": False})
        d = r.json()["data"]
        assert d["total_orders"] >= 5 and "ai_analysis" in d

    @pytest.mark.asyncio
    async def test_05_idempotent_ticket(self):
        with TestClient(app) as c:
            r1 = c.post("/api/logistics/analyze", params={"question": "x", "save_report": False})
            r2 = c.post("/api/logistics/analyze", params={"question": "x", "save_report": False})
        assert r1.json()["data"]["tickets_created"] >= 0
        assert r2.json()["data"]["tickets_created"] == 0  # 第二次幂等跳过

    @pytest.mark.asyncio
    async def test_06_no_auto_ticket(self):
        with TestClient(app) as c:
            r = c.post("/api/logistics/analyze", params={
                "question": "x", "auto_create_tickets": False, "save_report": False
            })
        assert r.json()["data"]["tickets_created"] == 0

    @pytest.mark.asyncio
    async def test_07_empty_orders(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        agent = LogisticsAgent(db)
        result = await agent.analyze("空数据", auto_create_tickets=False)
        assert result.total_orders == 0 and result.delayed_orders == []
        db.close()

    @pytest.mark.asyncio
    async def test_08_model_failure_logged(self):
        from backend.core.llm_service import LLMService

        class BrokenLLM(LLMService):
            async def generate_json(self, *a, **k):
                raise RuntimeError("模型挂了")

        db = sessionmaker(bind=create_engine("sqlite:///:memory:"))()
        Base.metadata.create_all(db.get_bind())
        agent = LogisticsAgent(db, llm=BrokenLLM())
        with pytest.raises(RuntimeError):
            await agent.analyze("x", auto_create_tickets=False)
        assert agent.log_service.list_logs("logistics")[0].execution_status == "failed"
        db.close()

    def test_09_delayed_rule_not_delivered(self):
        # 规则：expected_date 过期但未送达 → delayed
        from datetime import date as D, timedelta
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        from backend.models import Logistics as L
        o = Order(order_no="T-1", product_id="P", status="in_transit")
        o.logistics = [L(tracking_status="in_transit", expected_date=D.today() - timedelta(days=3))]
        db.add(o); db.commit()
        assert any(d.order_no == "T-1" for d in LogisticsService(db).detect_delayed_orders())
        db.close()

    def test_10_delivered_not_delayed(self):
        from datetime import date as D, timedelta
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        from backend.models import Logistics as L
        o = Order(order_no="T-2", product_id="P", status="delivered")
        o.logistics = [L(tracking_status="delivered", expected_date=D.today() - timedelta(days=3))]
        db.add(o); db.commit()
        assert not any(d.order_no == "T-2" for d in LogisticsService(db).detect_delayed_orders())
        db.close()


# ---------- 运营 Agent（10 场景） ----------
class TestOperationsAgent:
    @pytest.mark.asyncio
    async def test_01_summary(self):
        with TestClient(app) as c:
            r = c.get("/api/operations/summary")
        assert r.json()["data"]["total_tasks"] >= 8

    @pytest.mark.asyncio
    async def test_02_departments(self):
        with TestClient(app) as c:
            r = c.get("/api/operations/departments")
        depts = [d["department"] for d in r.json()["data"]]
        assert "技术部" in depts and "物流部" in depts

    @pytest.mark.asyncio
    async def test_03_analyze_normal(self):
        with TestClient(app) as c:
            r = c.post("/api/operations/analyze", params={"question": "日报", "save_report": False})
        d = r.json()["data"]
        assert d["total_tasks"] > 0 and d["completion_rate"] >= 0

    @pytest.mark.asyncio
    async def test_04_filter_department(self):
        with TestClient(app) as c:
            r = c.post("/api/operations/analyze", params={
                "question": "日报", "department": "技术部", "save_report": False
            })
        d = r.json()["data"]
        assert all(x["department"] == "技术部" for x in d["departments"])

    @pytest.mark.asyncio
    async def test_05_empty_data(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        result = await OperationsAgent(db).analyze("空")
        assert result.total_tasks == 0 and result.completion_rate == 0.0
        db.close()

    @pytest.mark.asyncio
    async def test_06_model_failure_logged(self):
        from backend.core.llm_service import LLMService

        class BrokenLLM(LLMService):
            async def generate_json(self, *a, **k):
                raise RuntimeError("模型故障")

        db = sessionmaker(bind=create_engine("sqlite:///:memory:"))()
        Base.metadata.create_all(db.get_bind())
        agent = OperationsAgent(db, llm=BrokenLLM())
        with pytest.raises(RuntimeError):
            await agent.analyze("x")
        assert agent.log_service.list_logs("operations")[0].execution_status == "failed"
        db.close()

    def test_07_completion_rate(self):
        svc = OperationsService.__new__(OperationsService)
        tasks = [
            Task(title="a", status="completed"),
            Task(title="b", status="completed"),
            Task(title="c", status="pending"),
            Task(title="d", status="pending"),
        ]
        assert svc.calculate_completion_rate(tasks) == 50.0

    def test_08_completion_rate_empty(self):
        svc = OperationsService.__new__(OperationsService)
        assert svc.calculate_completion_rate([]) == 0.0

    def test_09_overdue_rule(self):
        from datetime import datetime, timedelta
        svc = OperationsService.__new__(OperationsService)
        overdue = Task(title="x", status="pending", deadline=datetime.now() - timedelta(days=1))
        done = Task(title="y", status="completed", deadline=datetime.now() - timedelta(days=1))
        future = Task(title="z", status="pending", deadline=datetime.now() + timedelta(days=1))
        result = svc.get_overdue_tasks([overdue, done, future])
        assert len(result) == 1 and result[0].title == "x"

    @pytest.mark.asyncio
    async def test_10_report_saved(self):
        with TestClient(app) as c:
            r = c.post("/api/operations/analyze", params={"question": "日报", "save_report": True})
            assert r.status_code == 200
            reports = c.get("/api/reports", params={"report_type": "operations"}).json()["data"]
        assert len(reports) >= 1
