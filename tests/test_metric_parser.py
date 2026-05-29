"""指标解析器测试。"""

from __future__ import annotations

import pytest

from expchron.capture.strategies.regex_strategy import RegexStrategy
from expchron.capture.strategies.json_strategy import JsonDictStrategy
from expchron.capture.strategies.kv_strategy import KeyValueLogStrategy
from expchron.capture.metric_parser import CompositeMetricParser


# ── RegexStrategy ────────────────────────────────────────────


def test_regex_strategy_loss() -> None:
    """测试 RegexStrategy 解析 loss: 0.5 格式。"""
    strategy = RegexStrategy()
    result = strategy.extract("Epoch 1 - loss: 0.5234")
    assert result is not None
    assert "loss" in result
    assert result["loss"] == pytest.approx(0.5234)


def test_regex_strategy_accuracy() -> None:
    """测试 RegexStrategy 解析 acc: 0.85 格式。"""
    strategy = RegexStrategy()
    result = strategy.extract("Epoch 1 - acc: 0.85")
    assert result is not None
    assert "accuracy" in result
    assert result["accuracy"] == pytest.approx(0.85)


def test_regex_strategy_multiple_metrics() -> None:
    """测试 RegexStrategy 一行提取多个指标。"""
    strategy = RegexStrategy()
    result = strategy.extract("Epoch 1/100 - loss: 2.3456 - acc: 0.1234")
    assert result is not None
    assert result["loss"] == pytest.approx(2.3456)
    assert result["accuracy"] == pytest.approx(0.1234)


def test_regex_strategy_no_match() -> None:
    """测试 RegexStrategy 无匹配返回 None。"""
    strategy = RegexStrategy()
    result = strategy.extract("Starting training...")
    assert result is None


def test_regex_strategy_custom_pattern() -> None:
    """测试 RegexStrategy 自定义模式。"""
    strategy = RegexStrategy(patterns=[
        ("f1_score", r"f1[:\s]+(?P<value>[\d.eE+-]+)"),
    ])
    result = strategy.extract("f1: 0.923")
    assert result is not None
    assert result["f1_score"] == pytest.approx(0.923)


# ── JsonDictStrategy ─────────────────────────────────────────


def test_json_strategy() -> None:
    """测试 JsonDictStrategy 解析 JSON 格式。"""
    strategy = JsonDictStrategy()
    result = strategy.extract('{"loss": 0.523, "accuracy": 0.87, "epoch": 5}')
    assert result is not None
    assert result["loss"] == pytest.approx(0.523)
    assert result["accuracy"] == pytest.approx(0.87)
    assert result["epoch"] == 5.0


def test_json_strategy_ignore_keys() -> None:
    """测试 JsonDictStrategy 忽略非指标字段。"""
    strategy = JsonDictStrategy()
    result = strategy.extract('{"step": 100, "timestamp": 1234567890, "loss": 0.5}')
    assert result is not None
    assert "step" not in result
    assert "timestamp" not in result
    assert "loss" in result


def test_json_strategy_string_values() -> None:
    """测试 JsonDictStrategy 忽略字符串值。"""
    strategy = JsonDictStrategy()
    result = strategy.extract('{"status": "ok", "loss": 0.5}')
    assert result is not None
    assert "status" not in result
    assert "loss" in result


def test_json_strategy_no_match() -> None:
    """测试 JsonDictStrategy 非 JSON 行返回 None。"""
    strategy = JsonDictStrategy()
    result = strategy.extract("Starting training...")
    assert result is None


def test_json_strategy_empty_object() -> None:
    """测试 JsonDictStrategy 空 JSON 对象返回 None。"""
    strategy = JsonDictStrategy()
    result = strategy.extract("{}")
    assert result is None


# ── KeyValueLogStrategy ──────────────────────────────────────


def test_kv_strategy() -> None:
    """测试 KeyValueLogStrategy 解析 key=value 格式。"""
    strategy = KeyValueLogStrategy()
    result = strategy.extract("loss=0.523 accuracy=0.87 lr=1e-4")
    assert result is not None
    assert result["loss"] == pytest.approx(0.523)
    assert result["accuracy"] == pytest.approx(0.87)
    assert result["lr"] == pytest.approx(1e-4)


def test_kv_strategy_colon_separator() -> None:
    """测试 KeyValueLogStrategy 解析 key: value 格式。"""
    strategy = KeyValueLogStrategy()
    result = strategy.extract("loss: 0.523  accuracy: 0.87")
    assert result is not None
    assert result["loss"] == pytest.approx(0.523)
    assert result["accuracy"] == pytest.approx(0.87)


def test_kv_strategy_ignore_keys() -> None:
    """测试 KeyValueLogStrategy 忽略非指标 key。"""
    strategy = KeyValueLogStrategy()
    result = strategy.extract("pid=1234 loss=0.5 rank=0")
    assert result is not None
    assert "pid" not in result
    assert "rank" not in result
    assert "loss" in result


def test_kv_strategy_no_match() -> None:
    """测试 KeyValueLogStrategy 无匹配返回 None。"""
    strategy = KeyValueLogStrategy()
    result = strategy.extract("Starting training...")
    assert result is None


# ── CompositeMetricParser ────────────────────────────────────


def test_composite_parser() -> None:
    """测试 CompositeMetricParser 组合解析。"""
    parser = CompositeMetricParser()

    # 正则格式
    result = parser.parse_line("Epoch 1 - loss: 0.5 - acc: 0.85")
    assert "loss" in result
    assert "accuracy" in result

    # JSON 格式
    result = parser.parse_line('{"loss": 0.3, "val_loss": 0.4}')
    assert "loss" in result
    assert "val_loss" in result

    # KV 格式
    result = parser.parse_line("lr=0.001 momentum=0.9")
    assert "lr" in result
    assert "momentum" in result


def test_composite_parser_parse_lines() -> None:
    """测试 CompositeMetricParser 批量解析。"""
    parser = CompositeMetricParser()
    lines = [
        "Starting training...",
        "Epoch 1 - loss: 0.5 - acc: 0.85",
        "Checkpoint saved to /tmp/model.pt",
        '{"loss": 0.3, "val_loss": 0.4}',
        "Epoch 2 - loss: 0.25 - acc: 0.92",
    ]
    results = parser.parse_lines(lines)
    assert len(results) == 3  # 只有 3 行有指标


def test_composite_parser_custom_strategy() -> None:
    """测试 CompositeMetricParser 添加自定义策略。"""
    parser = CompositeMetricParser(auto_register=False)
    assert len(parser.strategies) == 0

    parser.add_strategy(RegexStrategy())
    assert len(parser.strategies) == 1


def test_composite_parser_merge_results() -> None:
    """测试 CompositeMetricParser 合并多个策略结果。"""
    parser = CompositeMetricParser()
    # 一行同时包含 KV 和正则可匹配的内容
    result = parser.parse_line("Epoch 1 - loss: 0.5 - acc: 0.85 lr=0.001")
    # 正则提取 loss/accuracy，KV 提取 lr
    assert "loss" in result
    assert "accuracy" in result
    assert "lr" in result
