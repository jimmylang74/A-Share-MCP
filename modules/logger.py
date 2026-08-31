"""统一的日志配置模块。

提供 get_logger(name) 获取带统一格式的 logger:
- 控制台输出 (INFO)
- 滚动文件输出 (./logs/app.log, 保留 5 份, 单份 5MB)
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"
_LOG_FILE = _LOGS_DIR / "app.log"

_FORMAT = "%(asctime)s [%(levelname)s] %(name)s - %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_configured = False


def setup_logging(level: int = logging.INFO, log_file: Path | str | None = None) -> None:
    """初始化根 logger 的 handler（可重复调用，仅首次生效）。"""
    global _configured
    if _configured:
        return

    root = logging.getLogger()
    root.setLevel(level)

    handler_path = Path(log_file) if log_file is not None else _LOG_FILE
    if handler_path is not None:
        handler_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            handler_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
        root.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(_FORMAT, _DATEFMT))
    root.addHandler(console)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """获取模块级 logger（未初始化时自动初始化）。"""
    setup_logging()
    return logging.getLogger(name)