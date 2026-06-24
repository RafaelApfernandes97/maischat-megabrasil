from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any


class WebhookStore:
    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path or os.getenv("WEBHOOK_STORE_FILE", "data/processed_webhooks.json"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            data = self._read()
            value = data.get(key)
            return value if isinstance(value, dict) else None

    def set(self, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            data = self._read()
            data[key] = value
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def claim(self, key: str, value: dict[str, Any]) -> dict[str, Any] | None:
        """Atomically reserve a webhook key, returning the existing value on duplicates."""
        with self._lock:
            data = self._read()
            existing = data.get(key)
            if isinstance(existing, dict):
                return existing

            data[key] = value
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return None

    def delete(self, key: str) -> None:
        with self._lock:
            data = self._read()
            if key not in data:
                return
            data.pop(key, None)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

        return data if isinstance(data, dict) else {}
