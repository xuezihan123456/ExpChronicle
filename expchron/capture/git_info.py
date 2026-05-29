"""Git 信息采集器：commit hash、branch、dirty 状态。"""

from __future__ import annotations

import asyncio
from typing import Any

from expchron.capture.collector import RunContext, register


async def _run_git(*args: str, cwd: str | None = None) -> str:
    """异步执行 git 命令，返回 stdout。"""
    proc = await asyncio.create_subprocess_exec(
        "git", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    stdout, _ = await proc.communicate()
    return stdout.decode().strip()


@register
class GitInfoCollector:
    """采集当前仓库的 Git 信息。"""

    name = "git"
    priority = 10

    async def collect(self, ctx: RunContext) -> dict[str, Any]:
        cwd = str(ctx.work_dir)
        commit = await _run_git("rev-parse", "HEAD", cwd=cwd)
        branch = await _run_git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
        dirty = await _run_git("status", "--porcelain", cwd=cwd)
        return {
            "git_commit": commit,
            "git_branch": branch,
            "git_dirty": bool(dirty),
        }
