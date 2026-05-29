"""ExpChronicle CLI 入口。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table

console = Console()


@click.group()
@click.version_option(package_name="expchronicle")
def cli() -> None:
    """ExpChronicle - 轻量级 AI 实验记录工具"""
    ...


# ── 核心命令 ──────────────────────────────────────────────


@cli.command()
@click.argument("command", nargs=-1, type=click.UNPROCESSED)
@click.option("--name", default=None, help="实验名称")
@click.option("--budget", default=None, help="GPU 时长上限（如 2h、30m）")
@click.option("--budget-gpu", default=None, type=int, help="GPU 费用上限（美元）")
@click.option("--data-dir", default=None, help="数据集目录（自动采集指纹）")
@click.option("--monitor/--no-monitor", default=True, help="是否监控资源")
@click.option("--summary/--no-summary", default=False, help="是否生成 LLM 摘要")
@click.option("--notify", default=None, help="完成后通知方式（desktop/webhook）")
@click.option("--timeout", default=None, type=float, help="子进程超时秒数（超时自动 kill）")
def run(
    command: tuple[str, ...],
    name: str | None,
    budget: str | None,
    budget_gpu: int | None,
    data_dir: str | None,
    monitor: bool,
    summary: bool,
    notify: str | None,
    timeout: float | None,
) -> None:
    """运行并记录一次实验。"""
    if not command:
        console.print("[red]错误：请指定要运行的命令[/red]")
        raise SystemExit(1)
    asyncio.run(_run_async(command, name, budget, budget_gpu, data_dir, monitor, summary, notify, timeout))


async def _run_async(
    command: tuple[str, ...],
    name: str | None,
    budget: str | None,
    budget_gpu: int | None,
    data_dir: str | None,
    monitor: bool,
    summary: bool = False,
    notify: str | None = None,
    timeout: float | None = None,
    parent_id: int | None = None,
) -> None:
    """异步执行实验运行流程。"""
    from expchron.capture.runner import ExperimentRunner
    from expchron.storage.db import ExperimentDB

    cmd_list = list(command)
    console.print(f"[bold green]▶ 启动实验：[/bold green]{' '.join(cmd_list)}")

    db = ExperimentDB()
    experiment_id: int | None = None
    try:
        await db.init()

        # 创建实验记录
        content_hash = hashlib.sha256(" ".join(cmd_list).encode()).hexdigest()[:16]
        create_data: dict[str, Any] = {
            "name": name or " ".join(cmd_list[:2]),
            "command": " ".join(cmd_list),
            "working_dir": str(os.getcwd()),
            "start_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "running",
            "source": "run",
            "content_hash": content_hash,
        }
        if parent_id is not None:
            create_data["parent_id"] = parent_id
        experiment_id = await db.create_experiment(create_data)
        console.print(f"[dim]实验 ID: {experiment_id}[/dim]")

        # 运行实验
        runner = ExperimentRunner(command=cmd_list, timeout=timeout)
        result = await runner.run()

        # 写入采集数据（Git、环境）
        collector_data = result.collector_data
        update_data: dict[str, Any] = {
            "status": "success" if result.exit_code == 0 else "failed",
            "exit_code": result.exit_code,
            "end_time": result.end_time,
            "duration_sec": result.duration_sec,
        }
        if "git_commit" in collector_data:
            update_data["git_commit"] = collector_data["git_commit"]
            update_data["git_branch"] = collector_data["git_branch"]
            update_data["git_dirty"] = collector_data["git_dirty"]
        if "python_version" in collector_data:
            update_data["python_version"] = collector_data["python_version"]
            update_data["packages"] = str(collector_data.get("pip_freeze", {}))
            gpu_info = collector_data.get("gpu_info", {})
            if gpu_info.get("available"):
                update_data["gpu_name"] = gpu_info["name"]
        await db.update_experiment(experiment_id, update_data)

        # 写入参数
        from expchron.capture.param_parser import ParamParser
        params = ParamParser(cmd_list).parse()
        for key, value in params.items():
            await db.add_parameter(experiment_id, key, str(value), source="argparse")

        # 写入指标
        for metric in result.metrics:
            await db.add_metric(
                experiment_id,
                name=metric.get("name", "unknown"),
                value=metric.get("value", 0.0),
                step=metric.get("step"),
            )
        await db.flush_metrics()

        # 截断 stdout/stderr
        from expchron.capture.runner import truncate_output
        stdout = truncate_output(result.stdout_lines)
        stderr = truncate_output(result.stderr_lines)
        await db.update_experiment(experiment_id, {"stdout": stdout, "stderr": stderr})

        # 输出结果
        if result.exit_code == 0:
            console.print(f"[bold green]✓ 实验完成[/bold green] 耗时 {result.duration_sec:.1f}s")
        else:
            console.print(f"[bold red]✗ 实验失败[/bold red] 退出码 {result.exit_code} 耗时 {result.duration_sec:.1f}s")

    except Exception as exc:
        console.print(f"[bold red]✗ 实验异常：{exc}[/bold red]")
        if experiment_id is not None:
            try:
                await db.update_experiment(experiment_id, {
                    "status": "failed",
                    "end_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "stderr": str(exc),
                })
            except Exception:
                pass
        raise SystemExit(1) from exc
    finally:
        await db.close()


@cli.command("list")
@click.option("--status", "-s", "exp_status", type=click.Choice(["running", "success", "failed"]), help="按状态筛选")
@click.option("--limit", "-n", default=20, help="显示条数")
@click.option("--offset", default=0, help="分页偏移")
@click.option("--sort", default="created_at", type=click.Choice(["created_at", "duration_sec", "status"]), help="排序字段")
@click.option("--order", default="desc", type=click.Choice(["asc", "desc"]), help="排序方向")
@click.option("--search", help="搜索命令或名称")
@click.option("--tag", help="按标签筛选")
def list_experiments(exp_status: str | None, limit: int, offset: int, sort: str, order: str, search: str | None, tag: str | None) -> None:
    """列出实验记录。"""
    asyncio.run(_list_async(exp_status, limit, offset, sort, order, search, tag))


async def _list_async(
    exp_status: str | None, limit: int, offset: int,
    sort: str, order: str, search: str | None, tag: str | None,
) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        experiments, total = await db.list_experiments(
            status=exp_status, search=search, tag=tag,
            sort=sort, order=order, limit=limit, offset=offset,
        )
        if not experiments:
            console.print("[dim]没有找到实验记录[/dim]")
            return

        table = Table(title=f"实验列表（{offset + 1}-{offset + len(experiments)} / {total}）")
        table.add_column("ID", style="cyan", width=6)
        table.add_column("名称", style="bold")
        table.add_column("状态", width=10)
        table.add_column("耗时", justify="right")
        table.add_column("Git Commit", style="dim", width=10)
        table.add_column("创建时间", style="dim")

        for exp in experiments:
            status = exp.get("status", "")
            status_style = {"running": "yellow", "success": "green", "failed": "red"}.get(status, "")
            duration = f"{exp['duration_sec']:.1f}s" if exp.get("duration_sec") else "-"
            git = (exp.get("git_commit") or "-")[:8]
            table.add_row(
                str(exp["id"]),
                exp.get("name", ""),
                f"[{status_style}]{status}[/{status_style}]",
                duration,
                git,
                exp.get("created_at", ""),
            )
        console.print(table)
    finally:
        await db.close()


@cli.command()
@click.argument("experiment_id", type=int)
def show(experiment_id: int) -> None:
    """查看实验详情。"""
    asyncio.run(_show_async(experiment_id))


async def _show_async(experiment_id: int) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        console.print(f"\n[bold cyan]═══ 实验 #{exp['id']} ═══[/bold cyan]")
        console.print(f"  名称:     {exp.get('name', '-')}")
        console.print(f"  命令:     [bold]{exp.get('command', '-')}[/bold]")
        console.print(f"  工作目录: {exp.get('working_dir', '-')}")

        status = exp.get("status", "")
        status_style = {"running": "yellow", "success": "green", "failed": "red"}.get(status, "")
        console.print(f"  状态:     [{status_style}]{status}[/{status_style}]  退出码: {exp.get('exit_code', '-')}")

        if exp.get("duration_sec"):
            console.print(f"  耗时:     {exp['duration_sec']:.1f}s")
        if exp.get("git_commit"):
            console.print(f"  Git:      {exp['git_commit'][:8]} ({exp.get('git_branch', '-')}) dirty={exp.get('git_dirty', '-')}")
        if exp.get("gpu_name"):
            console.print(f"  GPU:      {exp['gpu_name']}")

        # 参数
        params = await db.get_parameters(experiment_id)
        if params:
            console.print(f"\n  [bold]参数[/bold]")
            for p in params:
                console.print(f"    {p['key']} = {p['value']}  [dim]({p.get('source', '-')})[/dim]")

        # 指标
        metric_names = await db.get_metric_names(experiment_id)
        if metric_names:
            console.print(f"\n  [bold]指标[/bold] ({', '.join(metric_names)})")
            for name in metric_names:
                metrics = await db.get_metrics(experiment_id, name=name)
                if metrics:
                    last = metrics[-1]
                    console.print(f"    {name}: {last['value']:.4f}  [dim](step {last.get('step', '-')})[/dim]")

        console.print(f"\n  创建时间: {exp.get('created_at', '-')}")
    finally:
        await db.close()


@cli.command()
@click.argument("id1", type=int)
@click.argument("id2", type=int)
def diff(id1: int, id2: int) -> None:
    """对比两次实验。"""
    asyncio.run(_diff_async(id1, id2))


async def _diff_async(id1: int, id2: int) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        exp1 = await db.get_experiment(id1)
        exp2 = await db.get_experiment(id2)
        if exp1 is None:
            console.print(f"[red]实验 #{id1} 不存在[/red]")
            raise SystemExit(1)
        if exp2 is None:
            console.print(f"[red]实验 #{id2} 不存在[/red]")
            raise SystemExit(1)

        table = Table(title=f"实验对比 #{id1} vs #{id2}")
        table.add_column("字段", style="bold")
        table.add_column(f"#{id1}", style="cyan")
        table.add_column(f"#{id2}", style="green")

        for field in ("name", "command", "status", "exit_code", "duration_sec", "git_commit", "git_branch", "gpu_name"):
            v1 = str(exp1.get(field, "-"))
            v2 = str(exp2.get(field, "-"))
            style = "yellow" if v1 != v2 else ""
            table.add_row(field, f"[{style}]{v1}[/{style}]", f"[{style}]{v2}[/{style}]")

        console.print(table)

        # 参数对比
        params1 = {p["key"]: p["value"] for p in await db.get_parameters(id1)}
        params2 = {p["key"]: p["value"] for p in await db.get_parameters(id2)}
        all_keys = sorted(set(params1) | set(params2))
        if all_keys:
            ptable = Table(title="参数差异")
            ptable.add_column("参数", style="bold")
            ptable.add_column(f"#{id1}", style="cyan")
            ptable.add_column(f"#{id2}", style="green")
            for k in all_keys:
                v1 = params1.get(k, "-")
                v2 = params2.get(k, "-")
                style = "yellow" if v1 != v2 else ""
                ptable.add_row(k, f"[{style}]{v1}[/{style}]", f"[{style}]{v2}[/{style}]")
            console.print(ptable)
    finally:
        await db.close()


@cli.command()
@click.argument("ids", nargs=-1, type=int)
def compare(ids: tuple[int, ...]) -> None:
    """对比多次实验参数和指标。"""
    asyncio.run(_compare_async(ids))


async def _compare_async(ids: tuple[int, ...]) -> None:
    if len(ids) < 2:
        console.print("[red]请指定至少两个实验 ID[/red]")
        raise SystemExit(1)

    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()

        # 基本信息表
        table = Table(title=f"实验对比 ({', '.join(f'#{i}' for i in ids)})")
        table.add_column("字段", style="bold")
        for eid in ids:
            table.add_column(f"#{eid}", style="cyan")

        experiments = []
        for eid in ids:
            exp = await db.get_experiment(eid)
            if exp is None:
                console.print(f"[red]实验 #{eid} 不存在[/red]")
                raise SystemExit(1)
            experiments.append(exp)

        for field in ("name", "status", "duration_sec", "git_commit", "gpu_name"):
            row = [field]
            for exp in experiments:
                row.append(str(exp.get(field, "-")))
            table.add_row(*row)

        console.print(table)

        # 参数表
        all_params = {}
        for eid in ids:
            for p in await db.get_parameters(eid):
                all_params.setdefault(p["key"], {})[eid] = p["value"]

        if all_params:
            ptable = Table(title="参数对比")
            ptable.add_column("参数", style="bold")
            for eid in ids:
                ptable.add_column(f"#{eid}", style="cyan")
            for k in sorted(all_params):
                row = [k]
                for eid in ids:
                    row.append(all_params[k].get(eid, "-"))
                ptable.add_row(*row)
            console.print(ptable)
    finally:
        await db.close()


@cli.command()
@click.argument("experiment_id", type=int)
@click.option("--override", "-o", multiple=True, help="覆盖参数 key=value")
def rerun(experiment_id: int, override: tuple[str, ...]) -> None:
    """重跑一次实验，可选覆盖参数。"""
    asyncio.run(_rerun_async(experiment_id, override))


async def _rerun_async(experiment_id: int, override: tuple[str, ...]) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        cmd = exp.get("command", "")
        if not cmd:
            console.print("[red]原实验无命令记录[/red]")
            raise SystemExit(1)

        # 应用覆盖参数
        cmd_parts = cmd.split()
        for o in override:
            if "=" in o:
                key, value = o.split("=", 1)
                key = key.lstrip("-")
                found = False
                for i, part in enumerate(cmd_parts):
                    if part == f"--{key}" or part == f"-{key[0]}":
                        if i + 1 < len(cmd_parts):
                            cmd_parts[i + 1] = value
                            found = True
                            break
                if not found:
                    cmd_parts.extend([f"--{key}", value])

        await db.add_audit("cli", "rerun", "experiment", experiment_id)
    finally:
        await db.close()

    # 实际执行重跑（使用独立的 db 连接）
    await _run_async(
        command=tuple(cmd_parts),
        name=f"rerun-{experiment_id}",
        budget=None, budget_gpu=None, data_dir=None,
        monitor=True, summary=False, notify=None, timeout=None,
        parent_id=experiment_id,
    )


@cli.command()
@click.argument("experiment_id", type=int)
@click.argument("tags", nargs=-1)
def tag(experiment_id: int, tags: tuple[str, ...]) -> None:
    """为实验添加 / 管理标签。"""
    asyncio.run(_tag_async(experiment_id, tags))


async def _tag_async(experiment_id: int, tags: tuple[str, ...]) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        if not tags:
            # 列出该实验的标签
            exp_tags = await db.get_tags_for_experiment(experiment_id)
            if exp_tags:
                console.print(f"实验 #{experiment_id} 的标签:")
                for t in exp_tags:
                    color = t.get("color") or "#888"
                    console.print(f"  [{color}]{t['name']}[/{color}]")
            else:
                console.print(f"实验 #{experiment_id} 暂无标签")
            return

        for t in tags:
            if t.startswith("-"):
                await db.remove_tag(experiment_id, t[1:])
                console.print(f"[yellow]已移除标签: {t[1:]}[/yellow]")
            else:
                await db.add_tag(experiment_id, t)
                console.print(f"[green]已添加标签: {t}[/green]")
    finally:
        await db.close()


@cli.command()
@click.argument("ids", nargs=-1, type=int)
@click.option("--format", "-f", "fmt", default="json", type=click.Choice(["json", "csv", "model-card"]))
@click.option("--output", "-o", default=".", help="输出目录")
def export(ids: tuple[int, ...], fmt: str, output: str) -> None:
    """批量导出实验数据。"""
    asyncio.run(_export_async(ids, fmt, output))


async def _export_async(ids: tuple[int, ...], fmt: str, output: str) -> None:
    import json
    from pathlib import Path
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        if not ids:
            experiments, _ = await db.list_experiments(limit=100)
            ids = tuple(e["id"] for e in experiments)

        out_dir = Path(output)
        out_dir.mkdir(parents=True, exist_ok=True)

        for eid in ids:
            exp = await db.get_experiment(eid)
            if exp is None:
                console.print(f"[yellow]跳过 #{eid}（不存在）[/yellow]")
                continue

            params = await db.get_parameters(eid)
            metrics = await db.get_metrics(eid)

            if fmt == "json":
                data = {
                    "schema_version": "1.0",
                    "experiment": {
                        "id": exp["id"],
                        "name": exp.get("name"),
                        "command": exp.get("command"),
                        "status": exp.get("status"),
                        "exit_code": exp.get("exit_code"),
                        "duration_sec": exp.get("duration_sec"),
                        "git": {
                            "commit": exp.get("git_commit"),
                            "branch": exp.get("git_branch"),
                            "dirty": exp.get("git_dirty"),
                        },
                        "parameters": params,
                        "metrics": metrics,
                    },
                }
                path = out_dir / f"exp_{eid}.json"
                path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                console.print(f"[green]已导出 #{eid} → {path}[/green]")

            elif fmt == "csv":
                import csv
                path = out_dir / f"exp_{eid}.csv"
                with path.open("w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(["type", "key", "value"])
                    for k in ("id", "name", "command", "status", "exit_code", "duration_sec", "git_commit"):
                        writer.writerow(["experiment", k, exp.get(k, "")])
                    for p in params:
                        writer.writerow(["parameter", p["key"], p["value"]])
                    for m in metrics:
                        writer.writerow(["metric", m["name"], m["value"]])
                console.print(f"[green]已导出 #{eid} → {path}[/green]")

            elif fmt == "model-card":
                path = out_dir / f"model_card_{eid}.md"
                lines = [
                    f"# Model Card: {exp.get('name', f'experiment-{eid}')}",
                    "",
                    "## Overview",
                    f"- **Experiment ID**: {eid}",
                    f"- **Command**: `{exp.get('command', '')}`",
                    f"- **Status**: {exp.get('status', '')}",
                    f"- **Duration**: {exp.get('duration_sec', 0):.1f}s",
                    "",
                ]
                if exp.get("git_commit"):
                    lines.extend([
                        "## Version Control",
                        f"- **Git Commit**: `{exp['git_commit']}`",
                        f"- **Branch**: {exp.get('git_branch', '-')}",
                        "",
                    ])
                if params:
                    lines.append("## Hyperparameters")
                    lines.append("")
                    lines.append("| Key | Value | Source |")
                    lines.append("|-----|-------|--------|")
                    for p in params:
                        lines.append(f"| {p['key']} | {p['value']} | {p.get('source', '-')} |")
                    lines.append("")
                if metrics:
                    lines.append("## Metrics")
                    lines.append("")
                    lines.append("| Metric | Value | Step |")
                    lines.append("|--------|-------|------|")
                    for m in metrics:
                        lines.append(f"| {m['name']} | {m['value']:.4f} | {m.get('step', '-')} |")
                    lines.append("")
                path.write_text("\n".join(lines), encoding="utf-8")
                console.print(f"[green]已导出 #{eid} → {path}[/green]")

            await db.add_audit("cli", "export", "experiment", eid, detail=fmt)
    finally:
        await db.close()


@cli.command()
@click.argument("ids", nargs=-1, type=int)
@click.option("--format", "-f", "fmt", default="bibtex", type=click.Choice(["bibtex", "latex", "markdown"]))
def cite(ids: tuple[int, ...], fmt: str) -> None:
    """生成论文引用格式。"""
    asyncio.run(_cite_async(ids, fmt))


async def _cite_async(ids: tuple[int, ...], fmt: str) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        for eid in ids:
            exp = await db.get_experiment(eid)
            if exp is None:
                console.print(f"[yellow]跳过 #{eid}（不存在）[/yellow]")
                continue

            name = exp.get("name", f"experiment-{eid}")
            cmd = exp.get("command", "")
            git = exp.get("git_commit", "")[:8]
            date = exp.get("created_at", "")[:10]

            if fmt == "bibtex":
                key = name.replace(" ", "_").replace("-", "_")
                entry = (
                    f"@misc{{{key}_{eid},\n"
                    f'  title = {{{name}}},\n'
                    f'  howpublished = {{ExpChronicle Experiment #{eid}}},\n'
                    f'  note = {{Command: {cmd}, Git: {git}}},\n'
                    f'  year = {{{date[:4]}}},\n'
                    f'}}'
                )
                console.print(f"\n[bold]% BibTeX for #{eid}[/bold]")
                console.print(entry)

            elif fmt == "latex":
                console.print(f"\n[bold]% LaTeX table row for #{eid}[/bold]")
                console.print(f"\\texttt{{{name}}} & {git} & {exp.get('status', '')} & {exp.get('duration_sec', 0):.1f}s \\\\")

            elif fmt == "markdown":
                console.print(f"\n**{name}** (#{eid})")
                console.print(f"- Command: `{cmd}`")
                console.print(f"- Git: `{git}`")
                console.print(f"- Status: {exp.get('status', '')}")

            await db.add_audit("cli", "cite", "experiment", eid, detail=fmt)
    finally:
        await db.close()


@cli.command()
@click.option("--x", required=True, help="X 轴参数名")
@click.option("--y", required=True, help="Y 轴参数名")
@click.option("--z", default=None, help="Z 轴参数名（可选）")
@click.option("--color", default="accuracy", help="颜色映射指标")
def explore(x: str, y: str, z: str | None, color: str) -> None:
    """3D 参数空间探索。"""
    ...


@cli.command()
@click.option("--metric", default="accuracy", help="目标指标")
@click.option("--maximize/--minimize", default=True, help="优化方向")
@click.option("--budget", default=5, type=int, help="实验预算")
@click.option("--from-history", is_flag=True, help="从历史实验推荐")
@click.option("--task", default=None, help="任务类型（classification/detection/nlp）")
def suggest(metric: str, maximize: bool, budget: int, from_history: bool, task: str | None) -> None:
    """贝叶斯参数推荐。"""
    ...


@cli.command()
@click.argument("action", type=click.Choice(["save", "list", "fork"]))
@click.argument("args", nargs=-1)
def template(action: str, args: tuple[str, ...]) -> None:
    """实验模板管理：save / list / fork。"""
    if action == "save":
        # args: experiment_id [--name xxx]
        if not args:
            console.print("[red]用法: expchron template save <experiment_id> --name <name>[/red]")
            raise SystemExit(1)
        experiment_id = int(args[0])
        name = None
        if "--name" in args:
            idx = args.index("--name")
            if idx + 1 < len(args):
                name = args[idx + 1]
        asyncio.run(_template_save_async(experiment_id, name))
    elif action == "list":
        asyncio.run(_template_list_async())
    elif action == "fork":
        if not args:
            console.print("[red]用法: expchron template fork <template_id> --name <new_name>[/red]")
            raise SystemExit(1)
        template_id = int(args[0])
        new_name = None
        if "--name" in args:
            idx = args.index("--name")
            if idx + 1 < len(args):
                new_name = args[idx + 1]
        asyncio.run(_template_fork_async(template_id, new_name))


async def _template_save_async(experiment_id: int, name: str | None) -> None:
    """从实验保存为模板。"""
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        params = await db.get_parameters(experiment_id)
        metrics = await db.get_metrics(experiment_id)

        config: dict[str, Any] = {
            "command": exp.get("command", ""),
            "working_dir": exp.get("working_dir", ""),
            "parameters": {p["key"]: p["value"] for p in params},
            "metrics_sample": [
                {"name": m["name"], "value": m["value"], "step": m.get("step")}
                for m in metrics[:20]
            ],
        }
        if exp.get("git_branch"):
            config["git_branch"] = exp["git_branch"]

        template_name = name or exp.get("name") or f"from-exp-{experiment_id}"

        template_id = await db.create_template(
            name=template_name,
            config_json=json.dumps(config, ensure_ascii=False, indent=2),
            description=f"从实验 #{experiment_id} 保存",
            source_experiment_id=experiment_id,
        )

        await db.add_audit("cli", "export", "template", template_id, f"saved from experiment #{experiment_id}")
        console.print(f"[bold green]✓ 模板已保存[/bold green] ID: {template_id}  名称: {template_name}")

    finally:
        await db.close()


async def _template_list_async() -> None:
    """列出所有模板。"""
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()
        templates = await db.list_templates()
        if not templates:
            console.print("[dim]暂无模板[/dim]")
            return

        table = Table(title=f"模板列表（共 {len(templates)} 个）")
        table.add_column("ID", style="cyan", width=6)
        table.add_column("名称", style="bold")
        table.add_column("版本", width=8)
        table.add_column("来源实验", width=10)
        table.add_column("父模板", width=8)
        table.add_column("创建时间", style="dim")

        for t in templates:
            source = str(t["source_experiment_id"]) if t.get("source_experiment_id") else "-"
            parent = str(t["parent_template_id"]) if t.get("parent_template_id") else "-"
            table.add_row(
                str(t["id"]),
                t.get("name", ""),
                t.get("version", "1.0.0"),
                source,
                parent,
                t.get("created_at", ""),
            )
        console.print(table)
    finally:
        await db.close()


async def _template_fork_async(template_id: int, new_name: str | None) -> None:
    """Fork 模板。"""
    from expchron.storage.db import ExperimentDB

    if not new_name:
        console.print("[red]请通过 --name 指定新模板名称[/red]")
        raise SystemExit(1)

    db = ExperimentDB()
    try:
        await db.init()

        source = await db.get_template(template_id)
        if source is None:
            console.print(f"[red]模板 #{template_id} 不存在[/red]")
            raise SystemExit(1)

        new_id = await db.fork_template(template_id, new_name)

        await db.add_audit("cli", "export", "template", new_id, f"forked from template #{template_id}")
        console.print(f"[bold green]✓ 模板已 Fork[/bold green] 新 ID: {new_id}  名称: {new_name}")

    finally:
        await db.close()


@cli.command("import")
@click.option("--from", "source", required=True, type=click.Choice(["wandb", "mlflow", "tensorboard", "csv"]))
@click.option("--project", default=None, help="项目名（W&B）")
@click.option("--tracking-uri", default=None, help="MLflow tracking URI")
@click.option("--logdir", default=None, help="TensorBoard 日志目录")
@click.option("--file", default=None, help="CSV 文件路径")
def import_experiments(source: str, project: str | None, tracking_uri: str | None, logdir: str | None, file: str | None) -> None:
    """从外部工具导入实验。"""
    asyncio.run(_import_async(source, project, tracking_uri, logdir, file))


# ── 已知的"元数据列"，其余列视为参数 ───────────────────────────
_KNOWN_COLUMNS = frozenset({
    "command", "name", "status", "duration_sec",
    "exit_code", "start_time", "end_time",
    "git_commit", "git_branch", "working_dir",
    "gpu_name", "stdout", "stderr",
})


async def _import_async(
    source: str,
    project: str | None,
    tracking_uri: str | None,
    logdir: str | None,
    file: str | None,
) -> None:
    """异步执行导入流程，分派到各数据源。"""
    if source == "csv":
        if not file:
            console.print("[red]错误：CSV 导入需要 --file 参数[/red]")
            raise SystemExit(1)
        await _import_csv(file)
    elif source == "wandb":
        await _import_wandb(project)
    elif source == "mlflow":
        await _import_mlflow(tracking_uri)
    elif source == "tensorboard":
        await _import_tensorboard(logdir)


# ── CSV 导入（核心，无额外依赖） ────────────────────────────────


async def _import_csv(file_path: str) -> None:
    """从 CSV 文件导入实验记录。

    支持的列：command, name, status, duration_sec, exit_code,
    start_time, end_time, git_commit, git_branch, working_dir,
    gpu_name, stdout, stderr。

    其余列自动识别为参数（key=value）。

    用 content_hash 去重，避免重复导入。
    """
    import csv
    from pathlib import Path
    from expchron.storage.db import ExperimentDB

    csv_path = Path(file_path)
    if not csv_path.exists():
        console.print(f"[red]错误：文件不存在 → {file_path}[/red]")
        raise SystemExit(1)

    db = ExperimentDB()
    imported = 0
    skipped = 0
    failed = 0

    try:
        await db.init()

        with csv_path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None:
                console.print("[red]错误：CSV 文件为空或缺少表头[/red]")
                raise SystemExit(1)

            fieldnames = [fn.strip() for fn in reader.fieldnames]

            for row_num, row in enumerate(reader, start=2):
                # 清理空白
                row = {k.strip(): v.strip() if v else "" for k, v in row.items()}

                command = row.get("command", "")
                if not command:
                    console.print(f"[yellow]跳过第 {row_num} 行：缺少 command 列[/yellow]")
                    skipped += 1
                    continue

                # 计算 content_hash 用于去重
                content_hash = hashlib.sha256(command.encode()).hexdigest()[:16]

                # 检查是否已存在
                cursor = await db.db.execute(
                    "SELECT id FROM experiments WHERE content_hash = ?", (content_hash,)
                )
                existing = await cursor.fetchone()
                if existing:
                    console.print(
                        f"[dim]跳过第 {row_num} 行：已存在（#{existing[0]}）[/dim]"
                    )
                    skipped += 1
                    continue

                # 构建实验数据
                name = row.get("name") or " ".join(command.split()[:2])
                status = row.get("status", "success")
                if status not in ("running", "success", "failed"):
                    status = "success"

                create_data: dict[str, Any] = {
                    "name": name,
                    "command": command,
                    "working_dir": row.get("working_dir", ""),
                    "start_time": row.get("start_time") or time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "status": status,
                    "source": "import_csv",
                    "content_hash": content_hash,
                }

                # 可选的元数据列
                if row.get("end_time"):
                    create_data["end_time"] = row["end_time"]
                if row.get("duration_sec"):
                    try:
                        create_data["duration_sec"] = float(row["duration_sec"])
                    except ValueError:
                        pass
                if row.get("exit_code"):
                    try:
                        create_data["exit_code"] = int(row["exit_code"])
                    except ValueError:
                        pass
                if row.get("git_commit"):
                    create_data["git_commit"] = row["git_commit"]
                if row.get("git_branch"):
                    create_data["git_branch"] = row["git_branch"]
                if row.get("gpu_name"):
                    create_data["gpu_name"] = row["gpu_name"]
                if row.get("stdout"):
                    create_data["stdout"] = row["stdout"]
                if row.get("stderr"):
                    create_data["stderr"] = row["stderr"]

                try:
                    experiment_id = await db.create_experiment(create_data)

                    # 写入参数（非元数据列自动识别为参数）
                    for key in fieldnames:
                        if key not in _KNOWN_COLUMNS and row.get(key):
                            await db.add_parameter(
                                experiment_id, key, row[key], source="import_csv"
                            )

                    await db.add_audit(
                        "cli", "import", "experiment", experiment_id,
                        detail=f"csv:{csv_path.name}",
                    )
                    imported += 1
                except Exception as exc:
                    console.print(f"[red]导入第 {row_num} 行失败：{exc}[/red]")
                    failed += 1

        # 输出摘要
        console.print()
        console.print(f"[bold cyan]导入完成[/bold cyan]")
        console.print(f"  成功: [green]{imported}[/green]")
        console.print(f"  跳过: [yellow]{skipped}[/yellow]")
        console.print(f"  失败: [red]{failed}[/red]")

    finally:
        await db.close()


# ── W&B 导入（可选依赖） ──────────────────────────────────────


async def _import_wandb(project: str | None) -> None:
    """从 Weights & Biases 导入实验。"""
    from expchron.storage.db import ExperimentDB

    try:
        import wandb  # type: ignore[import-untyped]
    except ImportError:
        console.print("[red]错误：需要安装 wandb 包 → pip install wandb[/red]")
        raise SystemExit(1)

    if not project:
        console.print("[red]错误：W&B 导入需要 --project 参数[/red]")
        raise SystemExit(1)

    db = ExperimentDB()
    imported = 0
    skipped = 0
    failed = 0

    try:
        await db.init()
        api = wandb.Api()
        runs = api.runs(project)

        console.print(f"[bold]正在从 W&B 项目 {project} 导入...[/bold]")

        for run in runs:
            command = run.config.get("command", "") or " ".join(run.config.get("args", []))
            if not command:
                command = f"wandb:{run.name}"

            content_hash = hashlib.sha256(
                f"wandb:{run.id}:{command}".encode()
            ).hexdigest()[:16]

            # 去重
            cursor = await db.db.execute(
                "SELECT id FROM experiments WHERE content_hash = ?", (content_hash,)
            )
            if await cursor.fetchone():
                skipped += 1
                continue

            status_map = {"finished": "success", "failed": "failed", "running": "running"}
            status = status_map.get(run.state, "success")

            create_data: dict[str, Any] = {
                "name": run.name or f"wandb-{run.id}",
                "command": command,
                "working_dir": "",
                "start_time": str(run.created_at) if run.created_at else time.strftime("%Y-%m-%dT%H:%M:%S"),
                "status": status,
                "source": "import_wandb",
                "content_hash": content_hash,
            }

            try:
                experiment_id = await db.create_experiment(create_data)

                # 导入参数
                for key, value in run.config.items():
                    if key != "command":
                        await db.add_parameter(experiment_id, key, str(value), source="wandb")

                # 导入指标（summary 中的数值）
                for key, value in run.summary.items():
                    if isinstance(value, (int, float)):
                        await db.add_metric(experiment_id, name=key, value=float(value))

                await db.flush_metrics()
                await db.add_audit(
                    "cli", "import", "experiment", experiment_id,
                    detail=f"wandb:{project}/{run.id}",
                )
                imported += 1
            except Exception as exc:
                console.print(f"[red]导入 {run.name} 失败：{exc}[/red]")
                failed += 1

        console.print()
        console.print(f"[bold cyan]W&B 导入完成[/bold cyan]")
        console.print(f"  成功: [green]{imported}[/green]")
        console.print(f"  跳过: [yellow]{skipped}[/yellow]")
        console.print(f"  失败: [red]{failed}[/red]")

    finally:
        await db.close()


# ── MLflow 导入（可选依赖） ────────────────────────────────────


async def _import_mlflow(tracking_uri: str | None) -> None:
    """从 MLflow 导入实验。"""
    from expchron.storage.db import ExperimentDB

    try:
        import mlflow  # type: ignore[import-untyped]
        from mlflow.tracking import MlflowClient  # type: ignore[import-untyped]
    except ImportError:
        console.print("[red]错误：需要安装 mlflow 包 → pip install mlflow[/red]")
        raise SystemExit(1)

    db = ExperimentDB()
    imported = 0
    skipped = 0
    failed = 0

    try:
        await db.init()
        client = MlflowClient(tracking_uri=tracking_uri)
        experiments = client.search_experiments()

        console.print(f"[bold]正在从 MLflow 导入 {len(experiments)} 个实验...[/bold]")

        for exp in experiments:
            runs = client.search_runs([exp.experiment_id])
            for run in runs:
                command = run.data.params.get("command", "") or f"mlflow:{run.info.run_id}"

                content_hash = hashlib.sha256(
                    f"mlflow:{run.info.run_id}:{command}".encode()
                ).hexdigest()[:16]

                cursor = await db.db.execute(
                    "SELECT id FROM experiments WHERE content_hash = ?", (content_hash,)
                )
                if await cursor.fetchone():
                    skipped += 1
                    continue

                status_map = {
                    "FINISHED": "success", "FAILED": "failed",
                    "RUNNING": "running", "SCHEDULED": "running",
                }
                status = status_map.get(run.info.status, "success")

                start_time = time.strftime(
                    "%Y-%m-%dT%H:%M:%S",
                    time.localtime(run.info.start_time / 1000),
                ) if run.info.start_time else time.strftime("%Y-%m-%dT%H:%M:%S")

                duration_sec = None
                if run.info.end_time and run.info.start_time:
                    duration_sec = (run.info.end_time - run.info.start_time) / 1000.0

                create_data: dict[str, Any] = {
                    "name": run.data.tags.get("mlflow.runName", f"mlflow-{run.info.run_id}"),
                    "command": command,
                    "working_dir": "",
                    "start_time": start_time,
                    "status": status,
                    "source": "import_mlflow",
                    "content_hash": content_hash,
                }
                if duration_sec is not None:
                    create_data["duration_sec"] = duration_sec

                try:
                    experiment_id = await db.create_experiment(create_data)

                    # 导入参数
                    for key, value in run.data.params.items():
                        await db.add_parameter(experiment_id, key, value, source="mlflow")

                    # 导入指标
                    for key, value in run.data.metrics.items():
                        if isinstance(value, (int, float)):
                            await db.add_metric(experiment_id, name=key, value=float(value))

                    await db.flush_metrics()
                    await db.add_audit(
                        "cli", "import", "experiment", experiment_id,
                        detail=f"mlflow:{run.info.run_id}",
                    )
                    imported += 1
                except Exception as exc:
                    console.print(f"[red]导入 {run.info.run_id} 失败：{exc}[/red]")
                    failed += 1

        console.print()
        console.print(f"[bold cyan]MLflow 导入完成[/bold cyan]")
        console.print(f"  成功: [green]{imported}[/green]")
        console.print(f"  跳过: [yellow]{skipped}[/yellow]")
        console.print(f"  失败: [red]{failed}[/red]")

    finally:
        await db.close()


# ── TensorBoard 导入（可选依赖） ──────────────────────────────


async def _import_tensorboard(logdir: str | None) -> None:
    """从 TensorBoard tfevents 文件导入指标。"""
    from expchron.storage.db import ExperimentDB

    try:
        from tensorboard.backend.event_processing.event_accumulator import EventAccumulator  # type: ignore[import-untyped]
    except ImportError:
        console.print("[red]错误：需要安装 tensorboard 包 → pip install tensorboard[/red]")
        raise SystemExit(1)

    if not logdir:
        console.print("[red]错误：TensorBoard 导入需要 --logdir 参数[/red]")
        raise SystemExit(1)

    from pathlib import Path

    log_path = Path(logdir)
    if not log_path.exists():
        console.print(f"[red]错误：目录不存在 → {logdir}[/red]")
        raise SystemExit(1)

    db = ExperimentDB()
    imported = 0
    skipped = 0
    failed = 0

    try:
        await db.init()

        # 遍历子目录，每个子目录视为一个"实验"
        subdirs = [d for d in log_path.iterdir() if d.is_dir()]
        if not subdirs:
            # 如果没有子目录，尝试直接读取当前目录
            subdirs = [log_path]

        console.print(f"[bold]正在从 TensorBoard 日志目录导入 {len(subdirs)} 个实验...[/bold]")

        for subdir in subdirs:
            try:
                ea = EventAccumulator(str(subdir))
                ea.Reload()

                # 用目录名作为实验名
                name = subdir.name
                command = f"tensorboard:{subdir}"

                content_hash = hashlib.sha256(command.encode()).hexdigest()[:16]

                cursor = await db.db.execute(
                    "SELECT id FROM experiments WHERE content_hash = ?", (content_hash,)
                )
                if await cursor.fetchone():
                    skipped += 1
                    continue

                create_data: dict[str, Any] = {
                    "name": name,
                    "command": command,
                    "working_dir": str(subdir),
                    "start_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "status": "success",
                    "source": "import_tensorboard",
                    "content_hash": content_hash,
                }

                experiment_id = await db.create_experiment(create_data)

                # 导入标量指标
                scalar_tags = ea.Tags().get("scalars", [])
                for tag in scalar_tags:
                    events = ea.Scalars(tag)
                    for event in events:
                        await db.add_metric(
                            experiment_id,
                            name=tag,
                            value=event.value,
                            step=event.step,
                            timestamp=str(event.wall_time),
                        )
                await db.flush_metrics()

                await db.add_audit(
                    "cli", "import", "experiment", experiment_id,
                    detail=f"tensorboard:{subdir}",
                )
                imported += 1

            except Exception as exc:
                console.print(f"[red]导入 {subdir.name} 失败：{exc}[/red]")
                failed += 1

        console.print()
        console.print(f"[bold cyan]TensorBoard 导入完成[/bold cyan]")
        console.print(f"  成功: [green]{imported}[/green]")
        console.print(f"  跳过: [yellow]{skipped}[/yellow]")
        console.print(f"  失败: [red]{failed}[/red]")

    finally:
        await db.close()


@cli.command()
@click.option("--port", "-p", default=8501, help="服务端口")
def web(port: int) -> None:
    """启动 Web 面板。"""
    ...


@cli.command()
@click.argument("experiment_id", type=int)
@click.confirmation_option(prompt="确认删除?")
def delete(experiment_id: int) -> None:
    """删除实验记录。"""
    asyncio.run(_delete_async(experiment_id))


async def _delete_async(experiment_id: int) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)
        await db.delete_experiment(experiment_id)
        await db.add_audit("cli", "delete", "experiment", experiment_id)
        console.print(f"[green]已删除实验 #{experiment_id}[/green]")
    finally:
        await db.close()


@cli.command()
@click.option("--days", "-d", default=30, help="保留天数")
@click.option("--dry-run", is_flag=True, help="仅预览不执行")
@click.option("--before", default=None, help="清理此时间之前的实验（如 30d）")
@click.option("--keep-tags", multiple=True, help="保留带这些标签的实验")
@click.option("--archive-parquet", is_flag=True, help="归档为 Parquet 格式")
def clean(days: int, dry_run: bool, before: str | None, keep_tags: tuple[str, ...], archive_parquet: bool) -> None:
    """清理过期实验。"""
    asyncio.run(_clean_async(days, dry_run, before, keep_tags))


async def _clean_async(days: int, dry_run: bool, before: str | None, keep_tags: tuple[str, ...]) -> None:
    from datetime import datetime, timedelta
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        cutoff = before or (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        experiments, _ = await db.list_experiments(limit=10000)
        to_clean = [e for e in experiments if e.get("created_at", "") < cutoff]

        # 按标签过滤：查询 experiment_tags 关联表
        if keep_tags:
            keep_set = set(keep_tags)
            filtered = []
            for e in to_clean:
                cursor = await db.db.execute(
                    "SELECT t.name FROM experiment_tags et JOIN tags t ON et.tag_id = t.id WHERE et.experiment_id = ?",
                    (e["id"],),
                )
                exp_tags = {row[0] for row in await cursor.fetchall()}
                if not exp_tags & keep_set:
                    filtered.append(e)
            to_clean = filtered

        if not to_clean:
            console.print("[dim]没有需要清理的实验[/dim]")
            return

        console.print(f"[yellow]将清理 {len(to_clean)} 个实验（{cutoff} 之前）[/yellow]")
        if dry_run:
            for e in to_clean:
                console.print(f"  [dim]#{e['id']}[/dim] {e.get('name', '')} ({e.get('created_at', '')})")
            console.print("[dim]--dry-run 模式，未实际删除[/dim]")
        else:
            for e in to_clean:
                await db.delete_experiment(e["id"])
            console.print(f"[green]已清理 {len(to_clean)} 个实验[/green]")
    finally:
        await db.close()


@cli.command()
def status() -> None:
    """查看系统状态。"""
    import platform
    from pathlib import Path
    from expchron.storage.db import ExperimentDB

    console.print("[bold cyan]ExpChronicle 系统状态[/bold cyan]")
    console.print(f"  平台:     {platform.platform()}")
    console.print(f"  Python:   {platform.python_version()}")

    db_path = Path("~/.expchron/experiments.db").expanduser()
    if db_path.exists():
        size_mb = db_path.stat().st_size / 1024 / 1024
        console.print(f"  数据库:   {db_path} ({size_mb:.1f} MB)")
    else:
        console.print(f"  数据库:   [dim]尚未创建[/dim]")


@cli.command()
def stats() -> None:
    """查看实验统计概览。"""
    asyncio.run(_stats_async())


async def _stats_async() -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        data = await db.get_stats()
        console.print("[bold cyan]实验统计[/bold cyan]")
        console.print(f"  总实验数:   {data['total_experiments']}")
        for status_name, count in data.get("by_status", {}).items():
            style = {"running": "yellow", "success": "green", "failed": "red"}.get(status_name, "")
            if style:
                console.print(f"  {status_name}: [bold {style}]{count}[/bold {style}]")
            else:
                console.print(f"  {status_name}: {count}")
        console.print(f"  平均耗时:   {data['avg_duration_sec']:.1f}s")
    finally:
        await db.close()


@cli.command()
@click.argument("query")
def ask(query: str) -> None:
    """自然语言查询实验历史。"""
    ...


@cli.command()
@click.option("--metric", default="accuracy", help="分析指标")
def insights(metric: str) -> None:
    """查看参数-指标相关性洞察。"""
    asyncio.run(_insights_async(metric))


async def _insights_async(metric: str) -> None:
    from collections import defaultdict
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        # 1. 查询所有实验的指定指标最终值
        metric_rows = await db.get_all_final_metric_values(metric)
        if not metric_rows:
            console.print(f"[yellow]没有找到指标 [bold]{metric}[/bold] 的数据[/yellow]")
            return

        # 2. 查询每个实验的参数，并关联指标值
        # 结构: {param_key: {param_value: [metric_values]}}
        param_metric_map: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))

        for exp_id, metric_val in metric_rows:
            params = await db.get_parameters(exp_id)
            for p in params:
                param_metric_map[p["key"]][p["value"]].append(metric_val)

        if not param_metric_map:
            console.print("[yellow]没有找到参数数据[/yellow]")
            return

        # 3. 用 Rich 表格展示
        table = Table(title=f"参数-指标洞察（指标: {metric}）")
        table.add_column("参数名", style="cyan", min_width=12)
        table.add_column("参数值", style="bold", min_width=10)
        table.add_column("平均指标", style="green", justify="right")
        table.add_column("实验数", style="dim", justify="right")

        # 按参数名排序，同一参数内按平均指标降序
        for param_key in sorted(param_metric_map.keys()):
            value_map = param_metric_map[param_key]
            rows_for_param = []
            for param_val, vals in value_map.items():
                avg_val = sum(vals) / len(vals)
                rows_for_param.append((param_val, avg_val, len(vals)))
            # 按平均指标降序排列
            rows_for_param.sort(key=lambda x: x[1], reverse=True)

            for i, (param_val, avg_val, count) in enumerate(rows_for_param):
                key_display = param_key if i == 0 else ""
                table.add_row(
                    key_display,
                    str(param_val),
                    f"{avg_val:.4f}",
                    str(count),
                )
            # 参数分隔线
            table.add_section()

        console.print(table)
        console.print(f"\n[dim]共分析 {len(metric_rows)} 个实验，{len(param_metric_map)} 个参数维度[/dim]")
    finally:
        await db.close()


@cli.command()
@click.option("--commit", default=None, help="按 commit 过滤")
@click.option("--limit", default=100, help="最大节点数")
def lineage(commit: str | None, limit: int) -> None:
    """查看实验谱系图。"""
    asyncio.run(_lineage_async(commit, limit))


async def _lineage_async(commit: str | None, limit: int) -> None:
    from rich.tree import Tree
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()
        experiments = await db.get_lineage(commit=commit, limit=limit)

        if not experiments:
            console.print("[dim]暂无谱系关系[/dim]")
            return

        # 构建查找表和子节点映射
        by_id: dict[int, dict[str, Any]] = {}
        children_map: dict[int | None, list[int]] = {}
        for exp in experiments:
            eid = exp["id"]
            by_id[eid] = exp
            parent_id = exp.get("parent_id")
            children_map.setdefault(parent_id, []).append(eid)

        # 找到根节点（parent_id 为 None 或不在结果集中的节点）
        root_ids = children_map.get(None, [])
        # 补充：parent_id 指向结果集外的节点也算根
        for exp in experiments:
            pid = exp.get("parent_id")
            if pid is not None and pid not in by_id and exp["id"] not in root_ids:
                root_ids.append(exp["id"])

        if not root_ids:
            console.print("[dim]暂无谱系关系[/dim]")
            return

        def _status_style(status: str) -> str:
            return {
                "success": "green",
                "failed": "red",
                "running": "yellow",
            }.get(status, "dim")

        def _format_node(exp: dict[str, Any]) -> str:
            eid = exp["id"]
            name = exp.get("name") or f"experiment-{eid}"
            status = exp.get("status", "unknown")
            duration = exp.get("duration_sec")
            style = _status_style(status)
            dur_str = f" ({duration:.1f}s)" if duration else ""
            return (
                f"[bold]#{eid}[/bold] {name} "
                f"[{style}]{status}[/{style}]{dur_str}"
            )

        def _build_tree(parent_id: int | None, tree_node: Tree) -> None:
            for cid in children_map.get(parent_id, []):
                exp = by_id[cid]
                label = _format_node(exp)
                child_tree = tree_node.add(label)
                _build_tree(cid, child_tree)

        # 对每个根节点构建子树
        if len(root_ids) == 1:
            root_exp = by_id[root_ids[0]]
            tree = Tree(_format_node(root_exp))
            _build_tree(root_ids[0], tree)
        else:
            tree = Tree("[bold]实验谱系图[/bold]")
            for rid in root_ids:
                root_exp = by_id[rid]
                subtree = tree.add(_format_node(root_exp))
                _build_tree(rid, subtree)

        console.print(tree)
        console.print(
            f"\n[dim]共 {len(experiments)} 个节点"
            + (f"，commit 过滤: {commit}" if commit else "")
            + "[/dim]"
        )
    finally:
        await db.close()


@cli.command()
@click.option("--since", default=None, help="起始时间")
@click.option("--until", default=None, help="结束时间")
@click.option("--action", default=None, help="操作类型筛选")
@click.option("--export-csv", is_flag=True, help="导出为 CSV")
def audit(since: str | None, until: str | None, action: str | None, export_csv: bool) -> None:
    """查看审计日志。"""
    asyncio.run(_audit_async(since, until, action, export_csv))


async def _audit_async(since: str | None, until: str | None, action: str | None, export_csv: bool) -> None:
    from expchron.storage.db import ExperimentDB
    db = ExperimentDB()
    try:
        await db.init()
        logs = await db.get_audit(since=since, until=until, action=action)

        if not logs:
            console.print("[dim]没有审计日志[/dim]")
            return

        if export_csv:
            import csv
            import sys
            writer = csv.writer(sys.stdout)
            writer.writerow(["id", "actor", "action", "resource_type", "resource_id", "detail", "created_at"])
            for log in logs:
                writer.writerow([log["id"], log["actor"], log["action"], log["resource_type"], log["resource_id"], log.get("detail", ""), log["created_at"]])
            return

        table = Table(title="审计日志")
        table.add_column("ID", style="dim", width=6)
        table.add_column("操作者", style="cyan")
        table.add_column("操作", style="bold")
        table.add_column("资源", width=12)
        table.add_column("资源ID", width=8)
        table.add_column("详情", style="dim")
        table.add_column("时间", style="dim")

        for log in logs:
            table.add_row(
                str(log["id"]),
                log["actor"],
                log["action"],
                log["resource_type"],
                str(log["resource_id"]),
                log.get("detail", ""),
                log.get("created_at", ""),
            )
        console.print(table)
    finally:
        await db.close()


@cli.command()
@click.argument("experiment_id", type=int)
@click.option("--to", required=True, help="目标地址")
def share(experiment_id: int, to: str) -> None:
    """推送实验到队友。"""
    ...


@cli.command()
@click.option("--from", "source", required=True, help="来源地址")
def pull(source: str) -> None:
    """从队友拉取实验。"""
    ...


@cli.command()
@click.option("--port", "-p", default=8502, help="Hub 端口")
def hub(port: int) -> None:
    """启动局域网同步服务。"""
    ...


# ── 第九轮新增命令 ────────────────────────────────────────


@cli.command()
@click.argument("action", type=click.Choice(["create", "list"]))
@click.option("--name", default=None, help="插件名称")
@click.option("--type", "plugin_type", default=None, type=click.Choice(["collector", "strategy", "importer", "exporter", "notifier"]), help="插件类型")
def plugin(action: str, name: str | None, plugin_type: str | None) -> None:
    """插件管理：create / list。"""
    ...


@cli.command()
@click.option("--metric", default="accuracy", help="目标指标")
@click.option("--min-samples", default=5, type=int, help="最少样本数")
def prune(metric: str, min_samples: int) -> None:
    """搜索空间剪枝建议。"""
    asyncio.run(_prune_async(metric, min_samples))


async def _prune_async(metric: str, min_samples: int) -> None:
    import math
    from collections import defaultdict
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        # 1. 获取所有实验的该指标最终值
        metric_rows = await db.get_all_final_metric_values(metric)
        if not metric_rows:
            console.print(f"[yellow]没有找到指标 [bold]{metric}[/bold] 的数据[/yellow]")
            return

        # 2. 关联每个实验的参数
        # 结构: {param_key: {param_value: [metric_values]}}
        param_metric_map: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))

        for exp_id, metric_val in metric_rows:
            params = await db.get_parameters(exp_id)
            for p in params:
                param_metric_map[p["key"]][p["value"]].append(metric_val)

        if not param_metric_map:
            console.print("[yellow]没有找到参数数据[/yellow]")
            return

        # 3. 计算每个参数的影响度（按参数值分组，计算组间标准差）
        results: list[dict[str, Any]] = []
        for param_key, value_map in param_metric_map.items():
            # 跳过只有单一值的参数
            if len(value_map) < 2:
                continue

            # 计算每个参数值对应的平均指标
            group_means: list[float] = []
            all_values: list[float] = []
            total_samples = 0
            for param_val, vals in value_map.items():
                avg = sum(vals) / len(vals)
                group_means.append(avg)
                all_values.extend(vals)
                total_samples += len(vals)

            if total_samples < min_samples:
                continue

            # 影响度 = 组间均值的标准差（越大说明参数对指标影响越大）
            if len(group_means) < 2:
                impact = 0.0
            else:
                mean_of_means = sum(group_means) / len(group_means)
                variance = sum((m - mean_of_means) ** 2 for m in group_means) / len(group_means)
                impact = math.sqrt(variance)

            # 整体指标标准差（用于归一化）
            overall_mean = sum(all_values) / len(all_values)
            if len(all_values) > 1:
                overall_std = math.sqrt(
                    sum((v - overall_mean) ** 2 for v in all_values) / (len(all_values) - 1)
                )
            else:
                overall_std = 0.0

            # 相对影响度（归一化）
            relative_impact = impact / overall_std if overall_std > 0 else 0.0

            # 参数值范围
            param_values = sorted(value_map.keys())
            current_range = f"{param_values[0]} ~ {param_values[-1]}" if len(param_values) > 1 else param_values[0]

            # 找到最佳和最差参数值
            val_avg = {pv: sum(vs) / len(vs) for pv, vs in value_map.items()}
            best_val = max(val_avg, key=val_avg.get)
            worst_val = min(val_avg, key=val_avg.get)

            # 生成建议
            if relative_impact < 0.1:
                suggestion = "影响极小，建议固定为默认值"
                suggested_range = str(param_values[0])
                impact_label = "[dim]低[/dim]"
            elif relative_impact < 0.3:
                suggestion = f"影响较小，建议固定为 {best_val}"
                suggested_range = str(best_val)
                impact_label = "[yellow]中[/yellow]"
            else:
                suggestion = f"影响较大，建议聚焦 {best_val} 附近"
                # 缩小范围到最佳值附近
                try:
                    numeric_vals = [float(v) for v in param_values]
                    best_num = float(best_val)
                    close_vals = [v for v in numeric_vals if abs(v - best_num) / max(abs(best_num), 1e-10) < 0.3]
                    if len(close_vals) >= 2:
                        suggested_range = f"{min(close_vals)} ~ {max(close_vals)}"
                    else:
                        suggested_range = f"~{best_val}"
                except (ValueError, ZeroDivisionError):
                    suggested_range = f"~{best_val}"
                impact_label = "[bold red]高[/bold red]"

            results.append({
                "param_key": param_key,
                "current_range": current_range,
                "suggested_range": suggested_range,
                "impact": relative_impact,
                "impact_label": impact_label,
                "suggestion": suggestion,
                "total_samples": total_samples,
                "num_values": len(value_map),
            })

        if not results:
            console.print(f"[yellow]参数样本数不足（最少 {min_samples} 个），无法生成剪枝建议[/yellow]")
            return

        # 按影响度降序排列
        results.sort(key=lambda r: r["impact"], reverse=True)

        # 构建表格
        table = Table(title=f"搜索空间剪枝建议（指标: {metric}，最少样本: {min_samples}）")
        table.add_column("参数名", style="cyan", min_width=14)
        table.add_column("当前范围", style="bold", min_width=14)
        table.add_column("建议范围", style="green", min_width=14)
        table.add_column("影响度", justify="right", width=8)
        table.add_column("建议", min_width=30)

        for r in results:
            table.add_row(
                r["param_key"],
                r["current_range"],
                r["suggested_range"],
                r["impact_label"],
                r["suggestion"],
            )

        console.print(table)
        console.print(f"\n[dim]共分析 {len(param_metric_map)} 个参数维度，"
                      f"{len(results)} 个满足样本要求，"
                      f"{len(metric_rows)} 个实验包含指标 {metric}[/dim]")
    finally:
        await db.close()


@cli.command()
@click.argument("experiment_id", type=int)
def snapshot(experiment_id: int) -> None:
    """创建实验快照（代码+配置+环境）。"""
    asyncio.run(_snapshot_async(experiment_id))


async def _snapshot_async(experiment_id: int) -> None:
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        params = await db.get_parameters(experiment_id)
        metrics = await db.get_metrics(experiment_id)

        # 构建快照数据
        snapshot_data: dict[str, Any] = {
            "schema_version": "1.0",
            "snapshot_type": "experiment",
            "experiment_id": experiment_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "experiment": {
                "id": exp["id"],
                "name": exp.get("name"),
                "command": exp.get("command"),
                "working_dir": exp.get("working_dir"),
                "status": exp.get("status"),
                "exit_code": exp.get("exit_code"),
                "duration_sec": exp.get("duration_sec"),
                "start_time": exp.get("start_time"),
                "end_time": exp.get("end_time"),
            },
            "git": {
                "commit": exp.get("git_commit"),
                "branch": exp.get("git_branch"),
                "dirty": exp.get("git_dirty"),
            },
            "environment": {
                "python_version": exp.get("python_version"),
                "packages": exp.get("packages"),
                "gpu_name": exp.get("gpu_name"),
            },
            "parameters": [
                {"key": p["key"], "value": p["value"], "source": p.get("source")}
                for p in params
            ],
            "metrics": [
                {"name": m["name"], "value": m["value"], "step": m.get("step")}
                for m in metrics
            ],
        }

        # 保存快照到 ~/.expchron/snapshots/
        snapshot_dir = Path.home() / ".expchron" / "snapshots"
        snapshot_dir.mkdir(parents=True, exist_ok=True)

        timestamp = time.strftime("%Y%m%dT%H%M%S")
        filename = f"snapshot_{experiment_id}_{timestamp}.json"
        snapshot_path = snapshot_dir / filename

        snapshot_path.write_text(
            json.dumps(snapshot_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # 审计
        await db.add_audit("cli", "snapshot", "experiment", experiment_id, detail=str(snapshot_path))

        # 输出摘要
        console.print(f"[bold green]✓ 快照已创建[/bold green]")
        console.print(f"  实验:     #{experiment_id} {exp.get('name', '')}")
        console.print(f"  命令:     [bold]{exp.get('command', '-')}[/bold]")
        console.print(f"  参数数:   {len(params)}")
        console.print(f"  指标数:   {len(metrics)}")
        console.print(f"  快照路径: {snapshot_path}")

    finally:
        await db.close()


@cli.command()
@click.argument("experiment_id", type=int)
@click.confirmation_option(prompt="确认回滚到此实验状态?")
def rollback(experiment_id: int) -> None:
    """回滚到指定实验的状态。"""
    asyncio.run(_rollback_async(experiment_id))


async def _rollback_async(experiment_id: int) -> None:
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            raise SystemExit(1)

        cmd = exp.get("command", "")
        if not cmd:
            console.print("[red]原实验无命令记录，无法回滚[/red]")
            raise SystemExit(1)

        console.print(f"[bold cyan]回滚实验 #{experiment_id}[/bold cyan]")
        console.print(f"  原命令: [bold]{cmd}[/bold]")
        console.print(f"  原状态: {exp.get('status', '-')}")

        # 审计
        await db.add_audit("cli", "rollback", "experiment", experiment_id)

    finally:
        await db.close()

    # 使用独立的 db 连接执行重跑（parent_id 指向原实验，建立回滚链）
    cmd_parts = cmd.split()
    await _run_async(
        command=tuple(cmd_parts),
        name=f"rollback-{experiment_id}",
        budget=None, budget_gpu=None, data_dir=None,
        monitor=True, summary=False, notify=None, timeout=None,
        parent_id=experiment_id,
    )


@cli.command()
@click.argument("experiment_id", type=int)
def health(experiment_id: int) -> None:
    """查看实验健康评分。"""
    asyncio.run(_health_async(experiment_id))


async def _health_async(experiment_id: int) -> None:
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        exp = await db.get_experiment(experiment_id)
        if exp is None:
            console.print(f"[red]实验 #{experiment_id} 不存在[/red]")
            return

        score = 0
        details: list[tuple[str, str, str]] = []  # (项目, 加分, 说明)

        # 1. 状态评分（基础分）
        status = exp.get("status", "running")
        status_scores = {"success": 100, "failed": 0, "running": 50}
        base = status_scores.get(status, 50)
        score += base
        details.append(("状态", str(base), status))

        # 2. Git 信息
        if exp.get("git_commit"):
            score += 10
            details.append(("Git 信息", "+10", exp["git_commit"][:8]))
        else:
            details.append(("Git 信息", "+0", "无"))

        # 3. 指标数据
        metric_names = await db.get_metric_names(experiment_id)
        if metric_names:
            score += 15
            details.append(("指标数据", "+15", f"{len(metric_names)} 个指标"))
        else:
            details.append(("指标数据", "+0", "无"))

        # 4. 参数记录
        params = await db.get_parameters(experiment_id)
        if params:
            score += 10
            details.append(("参数记录", "+10", f"{len(params)} 个参数"))
        else:
            details.append(("参数记录", "+0", "无"))

        # 5. 耗时合理性
        duration = exp.get("duration_sec")
        if duration is not None:
            if duration < 600:  # < 10min
                score += 10
                details.append(("耗时合理", "+10", f"{duration:.1f}s (<10min)"))
            elif duration < 3600:  # < 1h
                score += 5
                details.append(("耗时合理", "+5", f"{duration:.1f}s (<1h)"))
            else:
                details.append(("耗时合理", "+0", f"{duration:.1f}s (>=1h)"))
        else:
            details.append(("耗时合理", "+0", "无耗时记录"))

        # 6. GPU 信息
        if exp.get("gpu_name"):
            score += 5
            details.append(("GPU 信息", "+5", exp["gpu_name"]))
        else:
            details.append(("GPU 信息", "+0", "无"))

        # 总分封顶 100
        score = min(score, 100)

        # 展示结果
        if score >= 80:
            score_style = "green"
            label = "健康"
        elif score >= 50:
            score_style = "yellow"
            label = "一般"
        else:
            score_style = "red"
            label = "较差"

        console.print(f"\n[bold cyan]实验 #{experiment_id} 健康评分[/bold cyan]")
        console.print(f"  总分: [bold {score_style}]{score}/100[/bold {score_style}]  [{label}]\n")

        table = Table(title="评分明细")
        table.add_column("项目", style="cyan", min_width=10)
        table.add_column("加分", justify="right", width=6)
        table.add_column("说明", style="dim")

        for name, bonus, desc in details:
            if bonus.startswith("+") and bonus != "+0":
                bonus_style = "green"
            elif bonus in ("+0", "0"):
                bonus_style = "dim"
            else:
                bonus_style = ""
            table.add_row(name, f"[{bonus_style}]{bonus}[/{bonus_style}]" if bonus_style else bonus, desc)

        console.print(table)
    finally:
        await db.close()


@cli.command()
@click.option("--ids", default=None, help="实验 ID 列表（逗号分隔）")
@click.option("--metric", default=None, help="用于效率计算的指标名（默认自动选择第一个可用指标）")
def benchmark(ids: str | None, metric: str | None) -> None:
    """硬件感知性能基准对比。"""
    asyncio.run(_benchmark_async(ids, metric))


async def _benchmark_async(ids: str | None, metric: str | None) -> None:
    import math
    from expchron.storage.db import ExperimentDB

    db = ExperimentDB()
    try:
        await db.init()

        # 确定要比较的实验 ID 列表
        if ids:
            id_list = [int(i.strip()) for i in ids.split(",") if i.strip()]
        else:
            experiments, _ = await db.list_experiments(status="success", limit=1000)
            id_list = [e["id"] for e in experiments]

        if not id_list:
            console.print("[yellow]没有找到可比较的实验[/yellow]")
            return

        # 收集每个实验的数据
        rows: list[dict[str, Any]] = []
        for eid in id_list:
            exp = await db.get_experiment(eid)
            if exp is None:
                continue

            duration = exp.get("duration_sec")
            gpu_mem = exp.get("peak_gpu_mem_mb")

            # 获取指标值
            metric_names = await db.get_metric_names(eid)
            if not metric_names:
                continue

            target_metric = metric or metric_names[0]
            metric_val = await db.get_final_metric_value(eid, target_metric)
            if metric_val is None:
                continue

            rows.append({
                "id": eid,
                "name": exp.get("name", ""),
                "metric_name": target_metric,
                "metric_val": metric_val,
                "duration": duration,
                "gpu_mem": gpu_mem,
            })

        if not rows:
            console.print("[yellow]没有找到包含指标数据的实验[/yellow]")
            return

        # 计算效率分数：metric / duration（越大越好）
        for r in rows:
            dur = r["duration"]
            if dur and dur > 0:
                r["eff_metric_dur"] = r["metric_val"] / dur
            else:
                r["eff_metric_dur"] = None

            gpu = r["gpu_mem"]
            if gpu and gpu > 0:
                r["eff_metric_gpu"] = r["metric_val"] / gpu
            else:
                r["eff_metric_gpu"] = None

        # 找到最佳和最差的效率分数（按 metric/duration）
        eff_values = [r["eff_metric_dur"] for r in rows if r["eff_metric_dur"] is not None]
        best_eff = max(eff_values) if eff_values else None
        worst_eff = min(eff_values) if eff_values else None

        # 构建表格
        metric_label = rows[0]["metric_name"] if rows else "metric"
        table = Table(title=f"硬件感知性能基准（指标: {metric_label}）")
        table.add_column("ID", style="cyan", width=6)
        table.add_column("名称", style="bold", min_width=16)
        table.add_column(f"{metric_label}", justify="right", min_width=10)
        table.add_column("耗时", justify="right", min_width=10)
        table.add_column("GPU 显存", justify="right", min_width=12)
        table.add_column("效率(指标/耗时)", justify="right", min_width=16)
        table.add_column("效率(指标/显存)", justify="right", min_width=16)

        for r in rows:
            dur_str = f"{r['duration']:.1f}s" if r["duration"] else "-"
            gpu_str = f"{r['gpu_mem']:.0f}MB" if r["gpu_mem"] else "-"

            eff_dur = r["eff_metric_dur"]
            if eff_dur is not None:
                if eff_dur == best_eff:
                    eff_dur_str = f"[bold green]{eff_dur:.4f}[/bold green]"
                elif eff_dur == worst_eff:
                    eff_dur_str = f"[bold red]{eff_dur:.4f}[/bold red]"
                else:
                    eff_dur_str = f"{eff_dur:.4f}"
            else:
                eff_dur_str = "-"

            eff_gpu = r["eff_metric_gpu"]
            eff_gpu_str = f"{eff_gpu:.6f}" if eff_gpu is not None else "-"

            table.add_row(
                str(r["id"]),
                r["name"],
                f"{r['metric_val']:.4f}",
                dur_str,
                gpu_str,
                eff_dur_str,
                eff_gpu_str,
            )

        console.print(table)
        console.print(f"\n[dim]共 {len(rows)} 个实验参与对比"
                      + (f"，指标: {metric_label}" if metric else "，指标: 自动选择")
                      + "[/dim]")
    finally:
        await db.close()
