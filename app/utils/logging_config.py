"""
基于 loguru 的统一日志配置。
"""

import sys
import os
from loguru import logger


def setup_logging(log_level: str = "INFO", log_file: str = "data/stock_advisor.log"):
    """配置 loguru 日志器，同时输出到控制台和文件。"""
    logger.remove()

    fmt = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<level>{message}</level>"
    )

    logger.add(
        sys.stderr,
        format=fmt,
        level=log_level,
        colorize=True,
    )

    log_dir = os.path.dirname(log_file)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    logger.add(
        log_file,
        format=fmt,
        level=log_level,
        rotation="10 MB",
        retention="30 days",
        encoding="utf-8",
    )

    logger.info(f"Logging initialized (level={log_level}, file={log_file})")
    return logger
