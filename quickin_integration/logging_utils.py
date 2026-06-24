from __future__ import annotations

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


SENSITIVE_KEYS = {
    "authorization",
    "token",
    "quickin_token",
    "webhook_secret",
    "password",
    "secret",
    "filedata",
    "_resume_source",
}


def configure_logging(default_level: str = "INFO") -> None:
    log_level = os.getenv("LOG_LEVEL", default_level).strip().upper()
    log_file = os.getenv("WEBHOOK_LOG_FILE", "logs/webhook.log").strip()

    Path(log_file).parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(getattr(logging, log_level, logging.INFO))
    root.handlers.clear()

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def safe_json(value: Any) -> str:
    return json.dumps(redact(value), ensure_ascii=False, default=str)


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            key_text = str(key)
            if key_text.lower() in SENSITIVE_KEYS:
                redacted[key] = "***"
            else:
                redacted[key] = redact(item)
        return redacted

    if isinstance(value, list):
        return [redact(item) for item in value]

    return value
