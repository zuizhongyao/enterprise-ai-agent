"""执行链路 API 测试：验证 HTTP 层契约与端到端可跑通。

与 test_execution_failure.py 的分工：
- failure 测内部机制（状态机、校验、熔断）
- 本文件测对外接口（路由、响应结构、全链路）
"""
import pytest
from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import (
    ExecutionStep,
    ExecutionTask,
    FollowupTask,
    Notification,
    TaskTypeState,
)


@pytest.fixture(scope="module", autouse=True)
def clean_execution_tables():
    """本模块使用真实库：开跑前清空执行数据，保证多次运行结果一致。"""
    db = SessionLocal()
    try:
        db.query(ExecutionStep).delete()
        db.query(ExecutionTask).delete()
        db.query(Notification).delete()
        db.query(FollowupTask).delete()
        db.query(TaskTypeState).delete()
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_01_task_types(client):
    r = client.get("/api/execution/task-types")
    assert r.status_code == 200
    data = r.json()["data"]
    assert len(data) >= 3
    types = {d["task_type"] for d in data}
    assert {"order_delayed", "inventory_low", "task_overdue"} <= types


def test_02_capabilities_describe_gates(client):
    r = client.get("/api/execution/capabilities")
    assert r.status_code == 200
    data = r.json()["data"]
    # 能力自描述必须包含三级闸门定义（这是面试要讲的边界）
    assert set(data["gates"].keys()) == {"L0", "L1", "L2"}
    assert any(t["forbidden_actions"] for t in data["task_types"]), "必须声明禁止动作"
    # 工具必须带风险等级
    assert all("risk_level" in t for t in data["tools"])


def test_03_trigger_validates_task_type(client):
    r = client.post(
        "/api/execution/trigger",
        json={"task_type": "not_a_real_type", "trigger_ref": "X-1"},
    )
    assert r.status_code == 400


def test_04_trigger_l0_l1_executes(client):
    """低库存任务：L1 自动执行，账本落库。P-101 库存 30 < 安全库存 50。"""
    r = client.post(
        "/api/execution/trigger",
        json={"task_type": "inventory_low", "trigger_ref": "P-101", "source": "test"},
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] in ("succeeded", "awaiting_approval")
    assert data["task_no"].startswith("TASK-")


def test_05_trigger_twice_is_idempotent(client):
    payload = {"task_type": "inventory_low", "trigger_ref": "P-104", "source": "test"}
    r1 = client.post("/api/execution/trigger", json=payload).json()["data"]
    r2 = client.post("/api/execution/trigger", json=payload).json()["data"]
    assert r2["task_no"] == r1["task_no"]
    assert r2["duplicate"] is True


def test_06_task_detail_has_steps(client):
    r = client.post(
        "/api/execution/trigger",
        json={"task_type": "inventory_low", "trigger_ref": "P-101", "source": "test"},
    ).json()["data"]
    task_no = r["task_no"]

    detail = client.get(f"/api/execution/tasks/{task_no}").json()["data"]
    assert detail["task_no"] == task_no
    assert len(detail["steps"]) >= 2, "至少包含 query 与 decide/execute 两步"
    # 证据必须可查，证明结论不是编的
    assert detail["evidence"]


def test_07_missing_task_returns_not_found(client):
    r = client.get("/api/execution/tasks/TASK-NOT-EXIST")
    body = r.json()
    assert body["success"] is False


def test_08_evidence_endpoint_separates_risk_levels(client):
    """证据接口必须同时给出模型自报等级与服务端裁定等级，用于对照告警。"""
    r = client.post(
        "/api/execution/trigger",
        json={"task_type": "inventory_low", "trigger_ref": "P-105", "source": "test"},
    ).json()["data"]
    detail = client.get(f"/api/execution/evidence/{r['task_no']}").json()["data"]
    assert "server_risk_level" in detail
    assert "model_risk_level" in detail


def test_09_scan_discovers_events(client):
    r = client.post("/api/execution/scan", params={"task_types": "inventory_low"})
    assert r.status_code == 200
    assert isinstance(r.json()["data"], list)


def test_10_health_returns_rows(client):
    r = client.get("/api/execution/health")
    assert r.status_code == 200
    for row in r.json()["data"]:
        assert "circuit_open" in row
        assert "consecutive_failures" in row


def test_11_reconcile_endpoint(client):
    r = client.post("/api/execution/reconcile")
    assert r.status_code == 200
    data = r.json()["data"]
    assert "scanned" in data


def test_12_followups_endpoint(client):
    r = client.get("/api/execution/followups")
    assert r.status_code == 200
    assert isinstance(r.json()["data"], list)


def test_13_pending_queue(client):
    r = client.get("/api/execution/pending")
    assert r.status_code == 200
    assert isinstance(r.json()["data"], list)


def test_14_tools_endpoint_still_works(client):
    """旧 /api/tools 不能被新工具体系破坏（兼容性回归）。"""
    r = client.get("/api/tools")
    assert r.status_code == 200
    names = {t["name"] for t in r.json()["data"]}
    assert "get_current_time" in names
    assert "query_order_detail" in names


def test_15_old_analysis_still_works(client):
    """执行化改造不能影响原有分析接口（61 个旧用例的核心保障）。"""
    r = client.post("/api/manager/analyze", params={"save_report": False})
    assert r.status_code == 200
    assert "ai_summary" in r.json()["data"]