"""极简 RAG：本地文档检索增强，回答带来源可追溯。

设计取舍：
- 不引入 Chroma/Pinecone 等重型向量库，用 NumPy + 本地 npz 索引，零额外服务。
- 真实模式用 OpenAI embeddings；mock 模式用词频向量降级，保证零 Key 可跑通。
- 语料默认取项目 docs/*.md，面试演示「问项目本身」效果最好。
- 索引懒加载 + mtime 检查，文档变更后自动重建。
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import numpy as np

from ..config import settings


class KnowledgeBase:
    """本地知识库：切分文档 → 向量化 → 余弦相似度检索。"""

    def __init__(self, docs_dir: str | None = None, index_path: str | None = None):
        self.docs_dir = Path(docs_dir or "docs")
        self.index_path = Path(index_path or settings.RAG_INDEX_PATH)
        self.chunk_size = settings.RAG_CHUNK_SIZE
        self._embeddings_client = None
        self._index: dict | None = None

    # ---------- 文档切分 ----------
    def load_documents(self) -> list[dict[str, str]]:
        """读取 docs 目录下的 .md/.txt，按字符数切段并保留来源。"""
        chunks: list[dict[str, str]] = []
        if not self.docs_dir.exists():
            return chunks
        for path in sorted(self.docs_dir.glob("*.md")) + sorted(self.docs_dir.glob("*.txt")):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for i in range(0, len(text), self.chunk_size):
                piece = text[i:i + self.chunk_size].strip()
                if len(piece) >= 20:
                    chunks.append({"text": piece, "source": f"{path.name}#{i // self.chunk_size + 1}"})
        return chunks

    # ---------- 向量化 ----------
    def _mock_embed(self, texts: list[str], dim: int = 256) -> np.ndarray:
        """零 Key 降级：字符 n-gram 哈希词频向量（确定性）。"""
        vectors = np.zeros((len(texts), dim), dtype=np.float32)
        for row, text in enumerate(texts):
            tokens = re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+", text.lower())
            for token in tokens:
                h = int(hashlib.md5(token.encode("utf-8")).hexdigest()[:8], 16)
                vectors[row, h % dim] += 1.0
            norm = np.linalg.norm(vectors[row])
            if norm > 0:
                vectors[row] /= norm
        return vectors

    async def _real_embed(self, texts: list[str]) -> np.ndarray:
        """真实模式：调用 OpenAI 兼容 embeddings 接口。"""
        if self._embeddings_client is None:
            if not settings.effective_api_key:
                raise RuntimeError("真实 embeddings 需要 DASHSCOPE_API_KEY 环境变量")
            from openai import AsyncOpenAI
            self._embeddings_client = AsyncOpenAI(
                api_key=settings.effective_api_key,
                base_url=settings.LLM_BASE_URL or None,
                timeout=settings.LLM_TIMEOUT,
            )
        # 百炼兼容接口的嵌入模型为 text-embedding-v3
        resp = await self._embeddings_client.embeddings.create(
            model="text-embedding-v3", input=texts
        )
        vectors = np.array([d.embedding for d in resp.data], dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.maximum(norms, 1e-8)

    async def embed(self, texts: list[str]) -> np.ndarray:
        if settings.LLM_PROVIDER == "mock":
            return self._mock_embed(texts)
        return await self._real_embed(texts)

    # ---------- 索引 ----------
    def _need_rebuild(self) -> bool:
        if not self.index_path.exists():
            return True
        index_mtime = self.index_path.stat().st_mtime
        for path in self.docs_dir.glob("*"):
            if path.is_file() and path.stat().st_mtime > index_mtime:
                return True
        return False

    async def build_index(self, force: bool = False) -> int:
        """构建并持久化索引，返回 chunk 数。"""
        if not force and not self._need_rebuild() and self._index is not None:
            return len(self._index["texts"])
        chunks = self.load_documents()
        if not chunks:
            self._index = {"vectors": np.zeros((0, 256), dtype=np.float32), "texts": [], "sources": []}
            return 0
        vectors = await self.embed([c["text"] for c in chunks])
        self._index = {
            "vectors": vectors,
            "texts": [c["text"] for c in chunks],
            "sources": [c["source"] for c in chunks],
        }
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            self.index_path,
            vectors=vectors,
            texts=np.array(self._index["texts"]),
            sources=np.array(self._index["sources"]),
        )
        return len(chunks)

    def _load_index_from_disk(self) -> dict | None:
        if not self.index_path.exists():
            return None
        try:
            with np.load(self.index_path, allow_pickle=True) as data:
                return {
                    "vectors": data["vectors"],
                    "texts": data["texts"].tolist(),
                    "sources": data["sources"].tolist(),
                }
        except Exception:  # noqa: BLE001
            return None

    # ---------- 检索 ----------
    async def search(self, query: str, top_k: int | None = None) -> list[dict]:
        """余弦相似度检索，返回 [{text, source, score}]。"""
        k = top_k or settings.RAG_TOP_K
        if self._index is None:
            self._index = self._load_index_from_disk() or {"vectors": np.zeros((0, 256)), "texts": [], "sources": []}
        if len(self._index["texts"]) == 0:
            await self.build_index()
        if len(self._index["texts"]) == 0:
            return []

        query_vec = await self.embed([query])
        matrix = self._index["vectors"]
        if query_vec.shape[1] != matrix.shape[1]:
            await self.build_index(force=True)
            matrix = self._index["vectors"]
        scores = matrix @ query_vec[0]
        top_idx = np.argsort(scores)[::-1][:k]
        return [
            {
                "text": self._index["texts"][i],
                "source": self._index["sources"][i],
                "score": round(float(scores[i]), 4),
            }
            for i in top_idx
        ]


# 单例
knowledge_base = KnowledgeBase()
