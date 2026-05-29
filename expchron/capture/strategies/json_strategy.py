"""JSON 字典指标提取策略。"""

from __future__ import annotations

import json
from typing import Any


class JsonDictStrategy:
    """从 JSON 格式的日志行中提取数值型指标。

    适用于结构化日志，如：
        {"loss": 0.523, "accuracy": 0.87, "epoch": 5}
    """

    name = "json_dict"

    def __init__(self, ignore_keys: set[str] | None = None) -> None:
        self._ignore_keys = ignore_keys or {"step", "timestamp", "time", "ts"}

    def extract(self, line: str) -> dict[str, Any] | None:
        """尝试将行解析为 JSON，提取所有数值字段。"""
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            data = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(data, dict):
            return None
        results: dict[str, Any] = {}
        for k, v in data.items():
            if k in self._ignore_keys:
                continue
            if isinstance(v, (int, float)):
                results[k] = float(v)
        return results if results else None
