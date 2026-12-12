"""RAG 知识问答契约。"""
from pydantic import BaseModel, Field


class RAGQuery(BaseModel):
    question: str = Field(min_length=1, description="用户问题")
    top_k: int = Field(default=3, ge=1, le=10, description="检索片段数量")


class RAGSource(BaseModel):
    source: str = Field(description="来源文件与段落编号")
    text: str = Field(description="原文片段")
    score: float = Field(description="相似度分数")


class RAGAnswer(BaseModel):
    answer: str = Field(description="基于检索上下文生成的回答")
    sources: list[RAGSource] = Field(default_factory=list, description="可追溯来源")
    provider: str = Field(description="当前 LLM provider，便于区分 mock/真实")
