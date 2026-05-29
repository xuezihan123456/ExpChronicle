"""实验运行器：asyncio 子进程包装，实时输出捕获 + SSE 广播。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from expchron.capture.collector import RunContext, get_collectors
from expchron.capture.metric_parser import CompositeMetricParser


@dataclass
class RunResult:
    """实验运行结果。"""

    exit_code: int | None = None
    stdout_lines: list[str] = field(default_factory=list)
    stderr_lines: list[str] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)
    collector_data: dict[str, Any] = field(default_factory=dict)
    duration_sec: float = 0.0
    start_time: str = ""
    end_time: str = ""


class ExperimentBroadcaster:
    """SSE 事件广播器，支持多订阅者。"""

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue[dict[str, Any]]] = []

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """订阅事件流，返回一个 Queue。"""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._queues.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        """取消订阅。"""
        self._queues.remove(q)

    async def broadcast(self, event: str, data: dict[str, Any]) -> None:
        """向所有订阅者广播事件。"""
        msg = {"event": event, "data": data}
        for q in self._queues:
            await q.put(msg)


class ExperimentRunner:
    """运行实验子进程，实时捕获输出，广播事件。"""

    def __init__(
        self,
        command: list[str],
        work_dir: str | None = None,
        broadcaster: ExperimentBroadcaster | None = None,
        timeout: float | None = None,
    ) -> None:
        self.command = command
        self.work_dir = work_dir
        self.broadcaster = broadcaster or ExperimentBroadcaster()
        self._parser = CompositeMetricParser()
        self.timeout = timeout

    async def run(self) -> RunResult:
        """执行实验并返回结果。"""
        result = RunResult()
        result.start_time = time.strftime("%Y-%m-%dT%H:%M:%S")
        start_ts = time.monotonic()

        # 采集器数据（Git、环境等）
        ctx = RunContext(work_dir=self.work_dir or ".")
        for collector in get_collectors():
            if collector.is_available():
                try:
                    data = await collector.collect(ctx)
                    result.collector_data.update(data)
                except Exception:
                    pass

        # 启动子进程
        proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.work_dir,
        )

        # 并发读取 stdout/stderr + 等待进程结束，统一超时控制
        async def _run_to_completion() -> int:
            await asyncio.gather(
                self._read_stream(proc.stdout, result.stdout_lines, "stdout"),
                self._read_stream(proc.stderr, result.stderr_lines, "stderr"),
            )
            return await proc.wait()

        try:
            result.exit_code = await asyncio.wait_for(_run_to_completion(), timeout=self.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            result.exit_code = -1
            result.stderr_lines.append(f"[expchron] Process killed after {self.timeout}s timeout")

        result.duration_sec = time.monotonic() - start_ts
        result.end_time = time.strftime("%Y-%m-%dT%H:%M:%S")

        # 广播完成事件
        status = "success" if result.exit_code == 0 else "failed"
        if result.exit_code == -1 and self.timeout:
            status = "timeout"
        await self.broadcaster.broadcast(
            "status",
            {"status": status, "exit_code": result.exit_code},
        )
        await self.broadcaster.broadcast("done", {})

        return result

    async def _read_stream(
        self,
        stream: asyncio.StreamReader | None,
        lines: list[str],
        stream_name: str,
    ) -> None:
        """逐行读取流，解析指标并广播。"""
        if stream is None:
            return
        async for raw_line in stream:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\n")
            lines.append(line)

            # 广播日志
            await self.broadcaster.broadcast(
                "log", {"type": stream_name, "line": line}
            )

            # 尝试解析指标
            parsed = self._parser.parse_line(line)
            if parsed:
                await self.broadcaster.broadcast("metric", parsed)


def truncate_output(lines: list[str], head: int = 200, tail: int = 800) -> str:
    """截断输出：保留前 head 行 + 后 tail 行，中间替换为提示。"""
    if len(lines) <= head + tail:
        return "\n".join(lines)
    omitted = len(lines) - head - tail
    return "\n".join(lines[:head]) + f"\n[... truncated {omitted} lines ...]\n" + "\n".join(lines[-tail:])
