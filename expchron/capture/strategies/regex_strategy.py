"""正则表达式指标提取策略。"""

from __future__ import annotations

import re
from typing import Any


class RegexStrategy:
    """基于正则表达式的指标提取，支持命名捕获组。"""

    name = "regex"

    # 内置常见 ML 日志模式
    BUILTIN_PATTERNS: list[tuple[str, str]] = [
        ("loss", r"loss[:\s]+(?P<value>[\d.eE+-]+)"),
        ("accuracy", r"acc(?:uracy)?[:\s]+(?P<value>[\d.eE+-]+)"),
        ("val_loss", r"val_loss[:\s]+(?P<value>[\d.eE+-]+)"),
        ("val_accuracy", r"val_acc(?:uracy)?[:\s]+(?P<value>[\d.eE+-]+)"),
        ("lr", r"(?:learning_rate|lr)[:\s]+(?P<value>[\d.eE+-]+)"),
        ("epoch", r"epoch[:\s]+(?P<value>\d+)"),
    ]

    def __init__(self, patterns: list[tuple[str, str]] | None = None) -> None:
        self._patterns = [
            (name, re.compile(pattern, re.IGNORECASE))
            for name, pattern in (patterns or self.BUILTIN_PATTERNS)
        ]

    def extract(self, line: str) -> dict[str, Any] | None:
        """从一行日志中提取指标，无匹配返回 None。"""
        results: dict[str, Any] = {}
        for metric_name, pattern in self._patterns:
            m = pattern.search(line)
            if m:
                try:
                    results[metric_name] = float(m.group("value"))
                except (ValueError, IndexError):
                    continue
        return results if results else None
