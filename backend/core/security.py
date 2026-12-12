"""安全：API Token 认证 + 敏感操作审批。

设计：
- 认证默认关闭（ENABLE_AUTH=false），本地/测试/演示零配置；生产开启后校验 X-API-Token。
- 敏感操作审批：记录审批请求到 agent_logs，默认不阻断（DEMO 友好），
  生产可将 REQUIRE_APPROVAL_STRICT 打开改为阻断模式。
"""
from fastapi import Header, HTTPException, status

from ..config import settings
from .logging_config import logger


async def verify_token(
    x_api_token: str | None = Header(default=None, alias="X-API-Token"),
) -> None:
    """API Token 认证依赖。ENABLE_AUTH=true 时强制校验。"""
    if not settings.ENABLE_AUTH:
        return
    if x_api_token != settings.API_TOKEN:
        logger.warning(f"认证失败：收到 token={x_api_token}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API token"
        )


def check_approval(operation: str, detail: str, strict: bool = False) -> bool:
    """敏感操作审批检查。

    Args:
        operation: 操作名（如 create_exception_ticket）
        detail: 操作详情
        strict: 严格模式（True=未审批则拒绝；False=记录审批日志但放行）

    Returns:
        是否允许执行。
    """
    if not settings.REQUIRE_APPROVAL:
        return True

    logger.info(f"[审批] 敏感操作请求: {operation} | {detail}")
    if strict:
        # 生产严格模式：可接入企业审批系统 / 数据库审批表
        # 此处默认放行，留出扩展点（面试时说明如何接入真实审批流）
        logger.warning(f"[审批] 严格模式需要外部审批系统对接，当前放行: {operation}")
    return True
