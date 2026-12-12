"""工具注册表：带风险等级与幂等元数据的工具规格。

与旧版（纯函数名字典）的区别：
- 每个工具声明 risk_level / idempotent / compensable / params_model，闸门与执行器据此决策。
- 风险等级是**服务端唯一真相**：模型自报的等级只用于对照告警，不参与放行判断。
- 兼容旧的 @tool_registry.register 装饰器，health.py 的 /api/tools 不受影响。
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel

RiskLevel = Literal["L0", "L1", "L2"]


class ToolResult(BaseModel):
    """工具统一返回结构。

    ok=False 表示明确失败；uncertain=True 表示「可能已产生副作用但结果未知」，
    必须由执行器用幂等键反查外部状态，绝不盲重试。
    """

    ok: bool = True
    uncertain: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    receipt: str = ""
    message: str = ""


@dataclass
class ToolSpec:
    """工具规格：执行器与闸门据此判断能不能做、要不要人工确认、怎么撤。"""

    name: str
    description: str
    func: Callable[..., Any]
    risk_level: RiskLevel = "L0"
    params_model: type[BaseModel] | None = None
    idempotent: bool = True
    compensable: bool = False
    compensator: Callable[..., Any] | None = None
    timeout: float = 10.0
    # 该工具允许在哪些任务类型下使用（None 表示不限制）
    allowed_task_types: tuple[str, ...] | None = None

    def describe(self) -> str:
        """给模型看的动作说明（不含内部实现细节）。"""
        if self.params_model is None:
            return f"{self.name}() - {self.description}"
        hints = ", ".join(
            f"{k}: {getattr(v.annotation, '__name__', str(v.annotation))}"
            for k, v in self.params_model.model_fields.items()
        )
        return f"{self.name}({hints}) - {self.description}"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "risk_level": self.risk_level,
            "idempotent": self.idempotent,
            "compensable": self.compensable,
        }


class ToolRegistry:
    """工具注册表。支持新旧两套注册方式并存。"""

    def __init__(self) -> None:
        self._tools: dict[str, Callable[..., Any]] = {}
        self._specs: dict[str, ToolSpec] = {}

    # ---------- 旧接口（保持兼容，health.py 依赖） ----------
    def register(self, name: str, description: str = ""):
        def decorator(fn: Callable[..., Any]):
            self._tools[name] = fn
            fn._tool_description = description  # type: ignore[attr-defined]
            return fn

        return decorator

    # ---------- 新接口：带风险规格 ----------
    def register_spec(self, spec: ToolSpec) -> ToolSpec:
        self._specs[spec.name] = spec
        self._tools[spec.name] = spec.func
        return spec

    def spec(self, name: str) -> ToolSpec:
        if name not in self._specs:
            raise KeyError(f"未注册的动作: {name}")
        return self._specs[name]

    def has_spec(self, name: str) -> bool:
        return name in self._specs

    def specs(self, task_type: str | None = None) -> list[ToolSpec]:
        """按任务类型筛出可用工具。task_type=None 表示全部。"""
        result = []
        for spec in self._specs.values():
            if task_type is None or spec.allowed_task_types is None:
                result.append(spec)
            elif task_type in spec.allowed_task_types:
                result.append(spec)
        return result

    def names(self, task_type: str | None = None) -> list[str]:
        return [s.name for s in self.specs(task_type)]

    # ---------- 调用 ----------
    def call(self, name: str, *args, **kwargs) -> Any:
        if name not in self._tools:
            raise KeyError(f"未注册的工具: {name}")
        return self._tools[name](*args, **kwargs)

    def list_tools(self) -> list[dict[str, str]]:
        """旧接口：/api/tools 使用。新旧工具合并输出。"""
        merged: list[dict[str, str]] = [
            {"name": name, "description": getattr(fn, "_tool_description", "")}
            for name, fn in self._tools.items()
            if name not in self._specs
        ]
        merged.extend(
            {"name": s.name, "description": f"[{s.risk_level}] {s.description}"}
            for s in self._specs.values()
        )
        return merged

    @staticmethod
    def validate_params(spec: ToolSpec, params: dict[str, Any]) -> dict[str, Any]:
        """用 params_model 强校验参数：多传/少传/类型错一律拒绝。"""
        if spec.params_model is None:
            return params
        return spec.params_model(**params).model_dump()

    @staticmethod
    def signature_hint(spec: ToolSpec) -> str:
        try:
            return str(inspect.signature(spec.func))
        except (TypeError, ValueError):
            return "(...)"


tool_registry = ToolRegistry()


# ------ 基础演示工具（阶段一验证 Tool Calling 链路，保留） ------
@tool_registry.register(name="get_current_time", description="获取当前服务器时间")
def get_current_time() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


@tool_registry.register(name="calculate", description="计算两个数的四则运算")
def calculate(a: float, b: float, op: str = "add") -> float:
    operations = {
        "add": lambda: a + b,
        "sub": lambda: a - b,
        "mul": lambda: a * b,
        "div": lambda: a / b if b != 0 else float("inf"),
    }
    if op not in operations:
        raise ValueError(f"不支持的运算符: {op}")
    return operations[op]()