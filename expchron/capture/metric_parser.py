"""指标解析器：从日志文本中提取 loss、acc 等指标。"""

from __future__ import annotations

from typing import Any, Protocol

from expchron.capture.strategies.regex_strategy import RegexStrategy
from expchron.capture.strategies.json_strategy import JsonDictStrategy
from expchron.capture.strategies.kv_strategy import KeyValueLogStrategy


# ── 策略协议 ────────────────────────────────────────────────

class MetricStrategy(Protocol):
    """单条指标提取策略。"""

    name: str

    def extract(self, line: str) -> dict[str, Any] | None:
        """从一行日志中提取指标，无匹配返回 None。"""
        ...


# ── 组合解析器 ──────────────────────────────────────────────

class CompositeMetricParser:
    """组合多个 MetricStrategy，依次尝试提取指标。"""

    def __init__(self, auto_register: bool = True) -> None:
        self.strategies: list[MetricStrategy] = []
        if auto_register:
            self.strategies.append(JsonDictStrategy())
            self.strategies.append(RegexStrategy())
            self.strategies.append(KeyValueLogStrategy())

    def add_strategy(self, strategy: MetricStrategy) -> None:
        """注册一条提取策略。"""
        self.strategies.append(strategy)

    def parse_line(self, line: str) -> dict[str, Any]:
        """对单行日志尝试所有策略，合并结果。"""
        merged: dict[str, Any] = {}
        for strategy in self.strategies:
            result = strategy.extract(line)
            if result:
                merged.update(result)
        return merged

    def parse_lines(self, lines: list[str]) -> list[dict[str, Any]]:
        """对多行日志批量解析，返回非空结果列表。"""
        results: list[dict[str, Any]] = []
        for line in lines:
            parsed = self.parse_line(line)
            if parsed:
                results.append(parsed)
        return results
