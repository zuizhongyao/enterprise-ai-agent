"""阶段一冒烟测试：验证 API、数据库、LLM、工具调用链路。"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.core.llm_service import LLMService
from backend.core.tool_registry import tool_registry

client = TestClient(app)


def test_root():
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.json()["docs"] == "/docs"


def test_health():
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("ok", "degraded")
    assert "version" in data


def test_tools_endpoint():
    resp = client.get("/api/tools")
    assert resp.status_code == 200
    names = [t["name"] for t in resp.json()["data"]]
    assert "calculate" in names and "get_current_time" in names


def test_tool_call():
    assert tool_registry.call("calculate", 3, 4, op="mul") == 12
    with pytest.raises(KeyError):
        tool_registry.call("not_exist")


@pytest.mark.asyncio
async def test_llm_mock_json():
    service = LLMService(provider="mock")
    result = await service.generate_json("系统提示", "分析财务数据")
    assert set(result.keys()) == {"summary", "risks", "suggestions"}
    assert isinstance(result["risks"], list)
