"""验证 4 个 Agent 在指定 LLM provider 下的真实表现。

运行方式（API Key 统一从环境变量 DASHSCOPE_API_KEY 读取，不写入 .env/代码）：
    # mock 模式（默认，零成本）
    python scripts/verify_real_llm.py

    # 真实百炼模式（先 export DASHSCOPE_API_KEY=sk-xxxx）
    LLM_PROVIDER=openai python scripts/verify_real_llm.py

    # 用其他兼容接口时覆盖 base_url 和模型名
    LLM_PROVIDER=openai LLM_BASE_URL=https://api.deepseek.com LLM_MODEL=deepseek-chat python scripts/verify_real_llm.py

输出：每个 Agent 的提示词摘要、模型原始输出、Pydantic 校验结果、耗时、token 用量（如 SDK 返回）。
注意：本脚本不打印 API Key，请把运行结果中出现的任何疑似密钥内容脱敏后再提交。
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import settings
from backend.database import Base, SessionLocal, engine
from backend.core.llm_service import LLMService
from backend.agents.finance_agent import FinanceAgent
from backend.agents.logistics_agent import LogisticsAgent
from backend.agents.operations_agent import OperationsAgent
from backend.agents.manager_agent import ManagerAgent


def mask(text: str) -> str:
    """脱敏：把 sk- 开头的疑似 key 打码。"""
    import re
    return re.sub(r"sk-[A-Za-z0-9_-]{8,}", "sk-***REDACTED***", text)


async def run_one(name: str, coro_factory, llm: LLMService) -> dict:
    """执行单个 Agent 并采集结果。"""
    start = time.time()
    raw_outputs: list[str] = []

    original_generate = llm.generate

    async def traced_generate(system_prompt: str, user_prompt: str, **kwargs) -> str:
        result = await original_generate(system_prompt, user_prompt, **kwargs)
        raw_outputs.append(mask(result))
        return result

    llm.generate = traced_generate
    try:
        result = await coro_factory()
        status = "success"
        summary = getattr(result, "ai_analysis", None)
        data = result.model_dump() if hasattr(result, "model_dump") else str(result)
    except Exception as exc:  # noqa: BLE001
        status = "failed"
        summary = None
        data = f"{type(exc).__name__}: {exc}"
    finally:
        llm.generate = original_generate

    elapsed = round(time.time() - start, 3)
    return {
        "agent": name,
        "status": status,
        "elapsed_sec": elapsed,
        "ai_summary": summary.model_dump() if summary else None,
        "raw_llm_outputs": raw_outputs,
        "result_preview": mask(json.dumps(data, ensure_ascii=False, default=str))[:1200],
    }


async def main() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    print("=" * 70)
    print(f"LLM 验证 | provider={settings.LLM_PROVIDER} | model={settings.LLM_MODEL} | "
          f"base_url={settings.LLM_BASE_URL or '(default)'}")
    print("=" * 70)

    if settings.LLM_PROVIDER == "openai" and not settings.effective_api_key:
        print("ERROR: LLM_PROVIDER=openai 但未设置 DASHSCOPE_API_KEY 环境变量。")
        print("       请先执行：export DASHSCOPE_API_KEY=sk-xxxx（Windows PowerShell: $env:DASHSCOPE_API_KEY='sk-xxxx'）")
        sys.exit(1)

    llm = LLMService()
    cases = [
        ("FinanceAgent", lambda: FinanceAgent(db, llm).analyze("分析本月财务情况")),
        ("LogisticsAgent", lambda: LogisticsAgent(db, llm).analyze("检测物流异常")),
        ("OperationsAgent", lambda: OperationsAgent(db, llm).analyze("生成部门运营日报")),
        ("ManagerAgent", lambda: ManagerAgent(db, llm).run("请分析本月企业经营情况，找出最需要解决的三个问题并给出建议")),
    ]

    results = []
    for name, factory in cases:
        print(f"\n>>> {name}")
        r = await run_one(name, factory, llm)
        results.append(r)
        print(f"    status={r['status']} elapsed={r['elapsed_sec']}s")
        for i, out in enumerate(r["raw_llm_outputs"], 1):
            print(f"    LLM 原始输出 #{i}: {out[:400]}")
        if r["status"] == "failed":
            print(f"    ERROR: {r['result_preview'][:300]}")

    db.close()

    report = {
        "provider": settings.LLM_PROVIDER,
        "model": settings.LLM_MODEL,
        "base_url": settings.LLM_BASE_URL or None,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "results": results,
        "passed": sum(1 for r in results if r["status"] == "success"),
        "total": len(results),
    }
    print("\n" + "=" * 70)
    print(f"结果：{report['passed']}/{report['total']} 个 Agent 通过")

    out_dir = Path("docs")
    out_dir.mkdir(exist_ok=True)
    out_file = out_dir / "real_llm_run.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"详细结果已保存：{out_file}")

    if report["passed"] < report["total"]:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
