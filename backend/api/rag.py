"""RAG 知识问答 API。"""
from fastapi import APIRouter

from ..config import settings
from ..core.llm_service import LLMService
from ..core.rag_service import knowledge_base
from ..schemas.common import APIResponse
from ..schemas.rag import RAGAnswer, RAGQuery, RAGSource

router = APIRouter(prefix="/api/rag", tags=["rag"])


@router.post("/ask", response_model=APIResponse[RAGAnswer])
async def ask(payload: RAGQuery):
    """检索项目文档 → 带上下文问答 → 返回带来源的可追溯回答。"""
    hits = await knowledge_base.search(payload.question, payload.top_k)
    sources = [RAGSource(**h) for h in hits]

    if not hits:
        return APIResponse(data=RAGAnswer(
            answer="知识库中暂无可用文档，请先运行重建索引接口。",
            sources=[],
            provider=settings.LLM_PROVIDER,
        ))

    context = "\n\n".join(
        f"[来源: {h['source']}]\n{h['text']}" for h in hits
    )

    if settings.LLM_PROVIDER == "mock":
        # mock provider 只按角色返回通用 JSON，无法真正"读"文档。
        # 降级策略：直接返回检索到的原文片段，保证演示时可追溯、可核对。
        answer = "\n\n".join(
            f"[{h['source']}] {h['text']}" for h in hits[:2]
        )
    else:
        system_prompt = (
            "你是企业知识库助手。严格基于提供的文档片段回答用户问题，"
            "不要编造文档中没有的内容。如果文档不足以回答，明确说明。"
            "输出严格 JSON：{\"summary\": str, \"risks\": [str], \"suggestions\": [str]}。\n"
            "其中 summary 为直接回答，risks 列出依据不足的点，suggestions 列出可进一步查阅的方向。"
        )
        user_prompt = f"用户问题：{payload.question}\n\n文档片段：\n{context}"
        llm_result = await LLMService().generate_json(system_prompt, user_prompt)
        answer = llm_result.get("summary", "")

    return APIResponse(data=RAGAnswer(
        answer=answer,
        sources=sources,
        provider=settings.LLM_PROVIDER,
    ))


@router.post("/reindex", response_model=APIResponse[dict])
async def reindex():
    """手动重建知识库索引（文档变更后调用）。"""
    count = await knowledge_base.build_index(force=True)
    return APIResponse(data={"chunks": count, "index_path": str(knowledge_base.index_path)})
