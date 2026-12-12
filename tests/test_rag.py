"""RAG 模块测试：mock 模式下零 Key 可跑。"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.core.rag_service import KnowledgeBase

client = TestClient(app)


@pytest.mark.asyncio
async def test_chunk_documents():
    kb = KnowledgeBase()
    chunks = kb.load_documents()
    assert len(chunks) > 0
    assert all("text" in c and "source" in c for c in chunks)
    assert all("README.md" in c["source"] or ".md#" in c["source"] for c in chunks[:5])


@pytest.mark.asyncio
async def test_mock_embed_and_search():
    kb = KnowledgeBase(index_path="data/knowledge/test_index.npz")
    count = await kb.build_index(force=True)
    assert count > 0
    hits = await kb.search("总控 Agent 怎么做路由", top_k=3)
    assert len(hits) == 3
    assert all(0 <= h["score"] <= 1.001 for h in hits)
    assert all(h["source"] and h["text"] for h in hits)


@pytest.mark.asyncio
async def test_empty_knowledge_base():
    kb = KnowledgeBase(docs_dir="data/knowledge/empty_docs", index_path="data/knowledge/empty_index.npz")
    count = await kb.build_index(force=True)
    assert count == 0
    hits = await kb.search("任意问题", top_k=3)
    assert hits == []


def test_rag_api():
    resp = client.post("/api/rag/ask", json={"question": "总控 Agent 如何路由？", "top_k": 2})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "answer" in data
    assert len(data["sources"]) == 2
    assert data["provider"] == "mock"


def test_rag_api_validation():
    resp = client.post("/api/rag/ask", json={"question": "", "top_k": 2})
    assert resp.status_code == 422


def test_reindex_api():
    resp = client.post("/api/rag/reindex")
    assert resp.status_code == 200
    assert resp.json()["data"]["chunks"] > 0
