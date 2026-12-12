"""全局配置：统一从环境变量读取，支持 .env 文件。"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    APP_NAME: str = "Enterprise AI Agent"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True

    DATABASE_URL: str = "sqlite:///./data/agent.db"

    LLM_PROVIDER: str = "mock"
    # API Key 统一从 DASHSCOPE_API_KEY 环境变量读取（兼容旧 LLM_API_KEY 名称）
    DASHSCOPE_API_KEY: str = ""
    LLM_API_KEY: str = ""  # 兼容旧配置，优先用 DASHSCOPE_API_KEY
    LLM_MODEL: str = "qwen3.6-flash"
    # OpenAI 兼容端点：默认使用可用的百炼兼容接入地址（可由 LLM_BASE_URL 环境变量覆盖）
    # 阿里云官方端点：北京 https://dashscope.aliyuncs.com/compatible-mode/v1；
    # 新加坡 https://dashscope-intl.aliyuncs.com/compatible-mode/v1
    LLM_BASE_URL: str = "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
    LLM_TIMEOUT: int = 30
    LLM_MAX_RETRIES: int = 2

    @property
    def effective_api_key(self) -> str:
        """优先使用 DASHSCOPE_API_KEY，兼容旧 LLM_API_KEY。"""
        return self.DASHSCOPE_API_KEY or self.LLM_API_KEY

    SECRET_KEY: str = "change-me-in-production"
    API_TOKEN: str = "dev-token"

    # ---------- 工程化加固配置 ----------
    # 认证：默认关闭以便本地/测试零配置；生产设 true 并配置 API_TOKEN
    ENABLE_AUTH: bool = False
    # 敏感操作人工审批：默认开启（创建工单等敏感操作需先审批）
    REQUIRE_APPROVAL: bool = True
    # Agent 单次执行最大工具调用次数（防无限循环）
    MAX_TOOL_CALLS: int = 10
    # 日志级别与目录
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "./logs"
    # CORS 允许的来源（逗号分隔，* 表示全部）
    CORS_ORIGINS: str = "*"

    # ---------- RAG 知识库 ----------
    RAG_ENABLED: bool = True
    RAG_TOP_K: int = 3
    RAG_CHUNK_SIZE: int = 500
    RAG_INDEX_PATH: str = "data/knowledge/index.npz"

    # ---------- 执行化改造（事件驱动的任务执行） ----------
    # 执行链路总开关：关闭时 /api/execution/* 一律返回 503，不影响原有分析接口
    EXECUTION_ENABLED: bool = True
    # 单任务最大步数（真正生效的防循环上限，替代此前无人读取的 MAX_TOOL_CALLS）
    MAX_STEPS_PER_TASK: int = 6
    # L2 不可逆动作的审批有效期（分钟），超时自动 expired 放弃，不保持悬置
    APPROVAL_TTL_MINUTES: int = 120
    # 熔断：同一任务类型连续失败达到阈值后熔断
    CIRCUIT_BREAKER_THRESHOLD: int = 3
    # 熔断持续时长（分钟）
    CIRCUIT_BREAKER_COOLDOWN_MINUTES: int = 30
    # 核销：任务执行完成后等待多久回查业务状态（小时）
    RECONCILE_AFTER_HOURS: int = 24
    # 工具单次调用超时（秒），超时后按「不确定态」处理，用幂等键反查
    TOOL_CALL_TIMEOUT: float = 10.0


settings = Settings()
