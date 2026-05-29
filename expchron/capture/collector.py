"""采集器协议、运行上下文和注册表。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


# ── 采集器协议 ──────────────────────────────────────────────

@runtime_checkable
class Collector(Protocol):
    """所有采集器必须实现的接口。"""

    name: str
    priority: int = 50

    async def collect(self, ctx: RunContext) -> dict[str, Any]:
        """采集数据并返回字典。"""
        ...

    def is_available(self) -> bool:
        """检查当前环境是否支持此采集器。"""
        return True


# ── 运行上下文 ─────────────────────────────────────────────

@dataclass
class RunContext:
    """运行时上下文，供各采集器共享信息。"""

    work_dir: Path = field(default_factory=Path.cwd)
    run_id: str = ""
    extra_args: dict[str, Any] = field(default_factory=dict)


# ── 注册表 ─────────────────────────────────────────────────

_REGISTRY: list[Collector] = []


def register(cls: type[Collector]) -> type[Collector]:
    """类装饰器：将采集器实例注册到全局注册表。"""
    instance = cls()
    _REGISTRY.append(instance)
    return cls


def get_collectors() -> list[Collector]:
    """返回已注册的采集器列表。"""
    return list(_REGISTRY)
