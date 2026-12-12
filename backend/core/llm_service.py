"""统一大模型调用封装。

设计要点（对应 playbook 的 Agent 设计铁律）：
- 统一的 generate 接口，屏蔽不同模型 SDK 差异。
- JSON 结构化输出 + 失败重试 + 超时控制。
- mock provider：本地无 API Key 时返回确定性结构，保证项目零成本可跑通、可测试。
"""
import json
import asyncio
from typing import Any

from ..config import settings


class LLMService:
    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.LLM_PROVIDER
        self.model = settings.LLM_MODEL
        self.timeout = settings.LLM_TIMEOUT
        self.max_retries = settings.LLM_MAX_RETRIES
        self._client = None
        if self.provider == "openai" and settings.effective_api_key:
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(
                api_key=settings.effective_api_key,
                base_url=settings.LLM_BASE_URL or None,
                timeout=settings.LLM_TIMEOUT,
            )

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        response_format: dict | None = None,
    ) -> str:
        """统一模型调用入口，带超时与重试。"""
        if self.provider == "mock":
            return await self._mock_generate(system_prompt, user_prompt)

        if self._client is None:
            raise RuntimeError(
                f"LLM provider '{self.provider}' 未正确初始化，请检查 API Key 配置"
            )

        last_error = None
        for attempt in range(self.max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "timeout": self.timeout,
                }
                if response_format:
                    kwargs["response_format"] = response_format
                # qwen3.x 系列默认开启 thinking，思考内容会污染 JSON 输出；
                # 通过 extra_body 显式关闭（百炼兼容接口支持），其他模型忽略此参数。
                if self.model.startswith("qwen3"):
                    kwargs["extra_body"] = {"enable_thinking": False}
                resp = await self._client.chat.completions.create(**kwargs)
                return resp.choices[0].message.content or ""
            except Exception as exc:  # noqa: BLE001 - 统一封装需捕获所有上游异常
                last_error = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"LLM 调用失败（重试 {self.max_retries} 次）: {last_error}")

    @staticmethod
    def _clean_json_text(raw: str) -> str:
        """清洗模型输出：去掉代码块标记与前后空白。"""
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            parts = cleaned.split("```")
            cleaned = parts[1] if len(parts) > 1 else cleaned
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
        return cleaned.strip()

    async def generate_json(
        self, system_prompt: str, user_prompt: str, repair: bool = True
    ) -> dict:
        """调用模型并解析为 JSON 字典。

        真实模型比 mock 更容易输出多余文本、缺失字段或非合法 JSON。
        解析失败时把「原始输出 + 错误原因」回喂模型要求修正，再试一次；
        仍失败才抛可读错误，避免上游静默拿到脏数据。
        """
        raw = await self.generate(system_prompt, user_prompt)
        cleaned = self._clean_json_text(raw)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as first_exc:
            if not repair:
                raise ValueError(f"模型输出非合法 JSON: {raw[:200]}") from first_exc

            repair_prompt = (
                f"{user_prompt}\n\n"
                "【上一次输出校验失败】\n"
                f"原始输出：{raw[:800]}\n"
                f"错误原因：{first_exc}\n"
                "请只输出一个合法 JSON 对象（不要代码块标记、不要解释文字），"
                "包含 summary(str)/risks(list[str])/suggestions(list[str]) 三个字段。"
            )
            raw_retry = await self.generate(system_prompt, repair_prompt)
            cleaned_retry = self._clean_json_text(raw_retry)
            try:
                return json.loads(cleaned_retry)
            except json.JSONDecodeError as second_exc:
                raise ValueError(
                    f"模型输出两次均非合法 JSON: 首次={raw[:200]} 修复={raw_retry[:200]}"
                ) from second_exc

    async def _mock_generate(self, system_prompt: str, user_prompt: str) -> str:
        """本地确定性模拟输出，按 Agent 角色返回差异化 JSON（事实一致）。

        mock 只用于无 Key 时验证链路，不编造数据中的具体数字。
        """
        await asyncio.sleep(0.01)
        if "财务" in system_prompt:
            result = {
                "summary": "本期财务数据已汇总，收入与支出详情见统计指标。",
                "risks": ["支出结构需关注，部分类别占比较高", "利润受成本端影响存在波动"],
                "suggestions": ["进一步拆解成本构成", "对比历史同期收入变化趋势"],
            }
        elif "物流" in system_prompt:
            result = {
                "summary": "物流状态已核对，延迟订单与低库存商品见检测结果。",
                "risks": ["存在延迟订单，需及时跟进", "部分商品库存低于安全线"],
                "suggestions": ["对延迟订单创建工单并通知负责人", "对低库存商品尽快补货"],
            }
        elif "运营" in system_prompt:
            result = {
                "summary": "任务统计已完成，各部门完成率见统计数据。",
                "risks": ["存在延期任务，影响部门完成率", "部分部门完成率偏低"],
                "suggestions": ["跟进延期任务并明确责任人", "对完成率低的部门加强资源支持"],
            }
        else:
            result = {
                "summary": "数据分析已完成，详见结构化结果。",
                "risks": ["需关注数据中的异常项"],
                "suggestions": ["结合业务实际进一步核实"],
            }
        return json.dumps(result, ensure_ascii=False)


# 单例，供各业务模块复用
llm_service = LLMService()
