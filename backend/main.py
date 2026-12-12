"""FastAPI 应用入口。"""
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import Base, engine
from . import models  # noqa: F401 - 触发所有模型注册到 Base.metadata
from .api import health, finance, logistics, operations, agent, manager, rag, execution
from .core.error_handlers import register_error_handlers
from .core.logging_config import logger


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用启动时自动建表（生产环境应改用 Alembic 迁移）。"""
    Base.metadata.create_all(bind=engine)
    logger.info(
        f"{settings.APP_NAME} v{settings.APP_VERSION} 启动 | "
        f"DB={settings.DATABASE_URL.split('://')[0]} | LLM={settings.LLM_PROVIDER}"
    )
    yield
    logger.info("应用关闭")


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# 请求耗时日志中间件
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    elapsed = round((time.time() - start) * 1000, 1)
    logger.info(f"{request.method} {request.url.path} -> {response.status_code} ({elapsed}ms)")
    response.headers["X-Process-Time-Ms"] = str(elapsed)
    return response


# 全局异常处理
register_error_handlers(app)

# 路由
app.include_router(health.router)
app.include_router(finance.router)
app.include_router(logistics.router)
app.include_router(operations.router)
app.include_router(agent.router)
app.include_router(manager.router)
app.include_router(rag.router)
app.include_router(execution.router)


@app.get("/", tags=["system"])
def root():
    return {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs",
        "health": "/api/health",
    }
