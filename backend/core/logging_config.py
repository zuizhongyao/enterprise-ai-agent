"""日志系统：统一格式，控制台 + 文件双输出，按天滚动。"""
import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from ..config import settings


def setup_logging() -> logging.Logger:
    """配置并返回应用根 logger（幂等，重复调用不重复添加 handler）。"""
    logger = logging.getLogger("eai")
    logger.setLevel(getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO))
    if logger.handlers:
        return logger

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # 控制台
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logger.addHandler(console)

    # 文件（按天滚动，保留 7 天）
    try:
        log_dir = Path(settings.LOG_DIR)
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_dir / "app.log", when="midnight", backupCount=7, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as exc:  # noqa: BLE001 - 文件日志失败不应阻止应用启动
        logger.warning(f"文件日志初始化失败，仅使用控制台日志: {exc}")

    return logger


logger = setup_logging()
