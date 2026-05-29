"""Key=Value 日志提取策略。"""

from __future__ import annotations

import re
from typing import Any


class KeyValueLogStrategy:
    """从 key=value / key: value 格式的日志行中提取数值指标。

    匹配模式：
        loss=0.523  accuracy: 0.87  lr 1e-4
    """

    name = "kv_log"

    # 匹配 key=value 或 key: value
    _PATTERN = re.compile(
        r"(?P<key>[a-zA-Z_][\w.]*)\s*[=:]\s*(?P<value>[\d.eE+-]+)",
        re.IGNORECASE,
    )

    # 忽略常见非指标 key
    _IGNORE_KEYS = {"pid", "tid", "rank", "world_size", "step", "iter", "it"}

    def extract(self, line: str) -> dict[str, Any] | None:
        """提取所有 key=value 对。"""
        results: dict[str, Any] = {}
        for m in self._PATTERN.finditer(line):
            key = m.group("key").lower()
            if key in self._IGNORE_KEYS:
                continue
            try:
                results[key] = float(m.group("value"))
            except ValueError:
                continue
        return results if results else None
