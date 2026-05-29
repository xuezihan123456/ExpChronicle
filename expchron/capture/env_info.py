"""环境信息采集器：Python 版本、pip 包、GPU/CUDA 信息。"""

from __future__ import annotations

import asyncio
import platform
import sys
from typing import Any

from expchron.capture.collector import RunContext, register


async def _run_cmd(*args: str) -> str:
    """异步执行命令，返回 stdout。"""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    return stdout.decode().strip()


@register
class EnvInfoCollector:
    """采集 Python 环境和 GPU/CUDA 信息。"""

    name = "env"
    priority = 20

    async def collect(self, ctx: RunContext) -> dict[str, Any]:
        python_version = sys.version
        platform_str = platform.platform()

        # pip freeze
        pip_freeze = await self._get_pip_freeze()

        # GPU / CUDA
        gpu_info = await self._get_gpu_info()

        return {
            "python_version": python_version,
            "platform": platform_str,
            "pip_freeze": pip_freeze,
            "gpu_info": gpu_info,
        }

    async def _get_pip_freeze(self) -> dict[str, str]:
        """获取 pip freeze 输出，返回 {package: version} 字典。"""
        try:
            output = await _run_cmd(sys.executable, "-m", "pip", "freeze", "--quiet")
            packages: dict[str, str] = {}
            for line in output.splitlines():
                line = line.strip()
                if "==" in line:
                    name, version = line.split("==", 1)
                    packages[name.lower()] = version
                elif " @ " in line:
                    name = line.split(" @ ")[0].strip()
                    packages[name.lower()] = "editable"
            return packages
        except Exception:
            return {}

    async def _get_gpu_info(self) -> dict[str, Any]:
        """通过 nvidia-smi 获取 GPU 和 CUDA 信息。"""
        try:
            output = await _run_cmd(
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            )
            if not output:
                return {"available": False}
            parts = [p.strip() for p in output.split(",")]
            return {
                "available": True,
                "name": parts[0] if len(parts) > 0 else "unknown",
                "memory_mb": float(parts[1]) if len(parts) > 1 else 0.0,
                "driver_version": parts[2] if len(parts) > 2 else "unknown",
            }
        except FileNotFoundError:
            return {"available": False, "reason": "nvidia-smi not found"}
        except Exception as e:
            return {"available": False, "reason": str(e)}
