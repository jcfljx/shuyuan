"""日志工具。

任务日志既写入标准 logging，也进入任务事件流（由调用方收集）。
所有日志都会经过脱敏处理，避免 API Key / Cookie 泄漏。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from app.core.config import DATA_DIR
from app.security.redact import redact_text

_configured = False


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: D102
        text = super().format(record)
        return redact_text(text)


def setup_logging(level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    _configured = True
    root = logging.getLogger()
    root.setLevel(level.upper())
    fmt = RedactingFormatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)

    try:
        file_handler = RotatingFileHandler(
            DATA_DIR / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError:
        pass

    # 降低第三方库噪音
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
