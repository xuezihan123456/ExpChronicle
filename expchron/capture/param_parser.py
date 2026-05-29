"""参数解析器：从命令行参数中提取 --key value 形式的超参数。"""

from __future__ import annotations

from typing import Any


class ParamParser:
    """解析 --key value 形式的参数，返回结构化字典。"""

    def __init__(self, args: list[str]) -> None:
        self.args = args

    def parse(self) -> dict[str, Any]:
        """解析参数列表为字典。"""
        result: dict[str, Any] = {}
        i = 0
        while i < len(self.args):
            arg = self.args[i]
            if arg.startswith("--"):
                key = arg.lstrip("-").replace("-", "_")
                if "=" in key:
                    # --key=value 形式
                    k, v = key.split("=", 1)
                    result[k] = self._cast_value(v)
                elif i + 1 < len(self.args) and not self.args[i + 1].startswith("--"):
                    # --key value 形式
                    result[key] = self._cast_value(self.args[i + 1])
                    i += 1
                else:
                    # 布尔标志 --flag
                    result[key] = True
            elif arg.startswith("-") and len(arg) == 2:
                # 短参数 -k value
                key = arg[1:]
                if i + 1 < len(self.args) and not self.args[i + 1].startswith("-"):
                    result[key] = self._cast_value(self.args[i + 1])
                    i += 1
            i += 1
        return result

    @staticmethod
    def _cast_value(raw: str) -> Any:
        """尝试将字符串值转为 int / float / bool，无法转换则保留原字符串。"""
        # bool
        if raw.lower() in ("true", "yes", "1"):
            return True
        if raw.lower() in ("false", "no", "0"):
            return False
        # int
        try:
            return int(raw)
        except ValueError:
            pass
        # float
        try:
            return float(raw)
        except ValueError:
            pass
        return raw

    def parse_known(self) -> tuple[dict[str, Any], list[str]]:
        """解析已知参数，返回 (参数字典, 未识别的参数列表)。"""
        result: dict[str, Any] = {}
        unknown: list[str] = []
        i = 0
        while i < len(self.args):
            arg = self.args[i]
            if arg.startswith("--"):
                key = arg.lstrip("-").replace("-", "_")
                if "=" in key:
                    k, v = key.split("=", 1)
                    result[k] = self._cast_value(v)
                elif i + 1 < len(self.args) and not self.args[i + 1].startswith("--"):
                    result[key] = self._cast_value(self.args[i + 1])
                    i += 1
                else:
                    result[key] = True
            elif arg.startswith("-") and len(arg) == 2:
                key = arg[1:]
                if i + 1 < len(self.args) and not self.args[i + 1].startswith("-"):
                    result[key] = self._cast_value(self.args[i + 1])
                    i += 1
            else:
                unknown.append(arg)
            i += 1
        return result, unknown
