"""ExperimentDB CRUD 测试。"""

from __future__ import annotations

from datetime import datetime

import pytest

from expchron.storage.db import ExperimentDB


# ── Experiment CRUD ──────────────────────────────────────────


async def test_create_experiment(db: ExperimentDB) -> None:
    """创建实验并验证返回 ID。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })
    assert isinstance(exp_id, int)
    assert exp_id > 0


async def test_get_experiment(db: ExperimentDB) -> None:
    """查询实验并验证字段。"""
    exp_id = await db.create_experiment({
        "name": "test-run",
        "command": "python train.py --lr 0.001",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
        "status": "running",
    })

    exp = await db.get_experiment(exp_id)
    assert exp is not None
    assert exp["id"] == exp_id
    assert exp["name"] == "test-run"
    assert exp["command"] == "python train.py --lr 0.001"
    assert exp["status"] == "running"


async def test_get_experiment_not_found(db: ExperimentDB) -> None:
    """查询不存在的实验返回 None。"""
    exp = await db.get_experiment(9999)
    assert exp is None


async def test_list_experiments(db: ExperimentDB) -> None:
    """列出实验并验证分页。"""
    # 创建 3 个实验
    for i in range(3):
        await db.create_experiment({
            "command": f"python train_{i}.py",
            "working_dir": "/workspace",
            "start_time": datetime.now().isoformat(),
        })

    # 默认分页
    experiments, total = await db.list_experiments()
    assert total == 3
    assert len(experiments) == 3

    # limit=2
    experiments, total = await db.list_experiments(limit=2)
    assert total == 3
    assert len(experiments) == 2

    # offset=1
    experiments, total = await db.list_experiments(offset=1, limit=2)
    assert total == 3
    assert len(experiments) == 2


async def test_list_experiments_filter_status(db: ExperimentDB) -> None:
    """按状态筛选实验。"""
    await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
        "status": "running",
    })
    await db.create_experiment({
        "command": "python train2.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
        "status": "success",
    })

    experiments, total = await db.list_experiments(status="running")
    assert total == 1
    assert experiments[0]["status"] == "running"


async def test_update_experiment(db: ExperimentDB) -> None:
    """更新实验字段。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
        "status": "running",
    })

    await db.update_experiment(exp_id, {
        "status": "success",
        "exit_code": 0,
        "duration_sec": 123.4,
    })

    exp = await db.get_experiment(exp_id)
    assert exp is not None
    assert exp["status"] == "success"
    assert exp["exit_code"] == 0
    assert exp["duration_sec"] == pytest.approx(123.4)


async def test_delete_experiment(db: ExperimentDB) -> None:
    """删除实验。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.delete_experiment(exp_id)

    exp = await db.get_experiment(exp_id)
    assert exp is None


# ── Parameter 操作 ───────────────────────────────────────────


async def test_add_parameter(db: ExperimentDB) -> None:
    """添加参数。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.add_parameter(exp_id, "lr", "0.001", source="cli")
    await db.add_parameter(exp_id, "batch_size", "32", source="cli")

    params = await db.get_parameters(exp_id)
    assert len(params) == 2

    lr_param = next(p for p in params if p["key"] == "lr")
    assert lr_param["value"] == "0.001"
    assert lr_param["source"] == "cli"


async def test_add_parameter_replace(db: ExperimentDB) -> None:
    """重复 key 的参数会被替换。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.add_parameter(exp_id, "lr", "0.001")
    await db.add_parameter(exp_id, "lr", "0.01")  # 替换

    params = await db.get_parameters(exp_id)
    assert len(params) == 1
    assert params[0]["value"] == "0.01"


# ── Metric 操作 ──────────────────────────────────────────────


async def test_add_metric(db: ExperimentDB) -> None:
    """添加指标。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.add_metric(exp_id, "loss", 0.5, step=1)
    await db.add_metric(exp_id, "loss", 0.3, step=2)
    await db.add_metric(exp_id, "accuracy", 0.85, step=1, epoch=1)
    await db.flush_metrics()

    metrics = await db.get_metrics(exp_id)
    assert len(metrics) == 3

    loss_metrics = await db.get_metrics(exp_id, name="loss")
    assert len(loss_metrics) == 2


async def test_get_metric_names(db: ExperimentDB) -> None:
    """获取指标名称列表。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.add_metric(exp_id, "loss", 0.5, step=1)
    await db.add_metric(exp_id, "accuracy", 0.85, step=1)
    await db.add_metric(exp_id, "val_loss", 0.6, step=1)
    await db.flush_metrics()

    names = await db.get_metric_names(exp_id)
    assert names == ["accuracy", "loss", "val_loss"]


async def test_get_metrics_step_range(db: ExperimentDB) -> None:
    """按步数范围查询指标。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    for step in range(1, 11):
        await db.add_metric(exp_id, "loss", 1.0 / step, step=step)
    await db.flush_metrics()

    metrics = await db.get_metrics(exp_id, name="loss", start_step=3, end_step=7)
    assert len(metrics) == 5
    assert metrics[0]["step"] == 3
    assert metrics[-1]["step"] == 7


# ── Tag 操作 ─────────────────────────────────────────────────


async def test_tags(db: ExperimentDB) -> None:
    """标签增删查。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    # 添加标签
    await db.add_tag(exp_id, "baseline", color="#ff0000")
    await db.add_tag(exp_id, "resnet", color="#00ff00")

    # 查询实验标签
    tags = await db.get_tags_for_experiment(exp_id)
    assert len(tags) == 2
    tag_names = {t["name"] for t in tags}
    assert tag_names == {"baseline", "resnet"}

    # 列出所有标签
    all_tags = await db.list_tags()
    assert len(all_tags) == 2

    # 移除标签
    await db.remove_tag(exp_id, "baseline")
    tags = await db.get_tags_for_experiment(exp_id)
    assert len(tags) == 1
    assert tags[0]["name"] == "resnet"


async def test_add_tag_duplicate(db: ExperimentDB) -> None:
    """重复添加相同标签不会出错。"""
    exp_id = await db.create_experiment({
        "command": "python train.py",
        "working_dir": "/workspace",
        "start_time": datetime.now().isoformat(),
    })

    await db.add_tag(exp_id, "test")
    await db.add_tag(exp_id, "test")  # 幂等

    tags = await db.get_tags_for_experiment(exp_id)
    assert len(tags) == 1
