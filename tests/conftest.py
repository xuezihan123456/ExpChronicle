"""共享测试 fixture。"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from expchron.storage.db import ExperimentDB


@pytest.fixture
def tmp_work_dir(tmp_path: Path) -> Path:
    """提供临时工作目录。"""
    return tmp_path


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> ExperimentDB:
    """提供初始化好的临时数据库实例。"""
    db_path = tmp_path / "test.db"
    _db = ExperimentDB(db_path)
    await _db.init()
    yield _db
    await _db.close()


@pytest.fixture
def sample_args() -> list[str]:
    """提供示例命令行参数列表。"""
    return ["--lr", "0.001", "--batch_size", "32", "--epochs", "100"]


@pytest.fixture
def sample_log_lines() -> list[str]:
    """提供示例训练日志行。"""
    return [
        "Epoch 1/100 - loss: 2.3456 - acc: 0.1234",
        "Epoch 2/100 - loss: 1.9876 - acc: 0.2345",
        "Epoch 3/100 - loss: 1.5432 - acc: 0.4567",
    ]
