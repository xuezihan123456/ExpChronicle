"""实验数据库：基于 aiosqlite，WAL 模式，提供 CRUD 操作。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS experiments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT,
    command         TEXT NOT NULL,
    working_dir     TEXT NOT NULL,
    git_commit      TEXT,
    git_branch      TEXT,
    git_dirty       BOOLEAN,
    git_diff        TEXT,
    python_version  TEXT,
    packages        TEXT,
    gpu_name        TEXT,
    cuda_version    TEXT,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'success', 'failed')),
    exit_code       INTEGER,
    start_time      TIMESTAMP NOT NULL,
    end_time        TIMESTAMP,
    duration_sec    REAL,
    stdout          TEXT,
    stderr          TEXT,
    peak_gpu_mem_mb REAL,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notes           TEXT,
    summary         TEXT,
    source          TEXT NOT NULL DEFAULT 'run'
                    CHECK (source IN ('run', 'import_wandb', 'import_mlflow',
                                      'import_tensorboard', 'import_csv')),
    content_hash    TEXT,
    parent_id       INTEGER REFERENCES experiments(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS parameters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    key             TEXT NOT NULL,
    value           TEXT NOT NULL,
    source          TEXT,
    UNIQUE(experiment_id, key)
);

CREATE TABLE IF NOT EXISTS metrics (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    step            INTEGER,
    name            TEXT NOT NULL,
    value           REAL NOT NULL,
    timestamp       TIMESTAMP,
    epoch           INTEGER
);

CREATE TABLE IF NOT EXISTS artifacts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    path            TEXT NOT NULL,
    description     TEXT,
    size_bytes      INTEGER,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tags (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    color           TEXT,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS experiment_tags (
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    tag_id          INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (experiment_id, tag_id)
);

CREATE TABLE IF NOT EXISTS failure_signatures (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    pattern         TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN (
                        'oom', 'shape_mismatch', 'nan_loss',
                        'import_error', 'timeout', 'unknown')),
    confidence      REAL,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS templates (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    description     TEXT,
    source_experiment_id INTEGER REFERENCES experiments(id) ON DELETE SET NULL,
    parent_template_id   INTEGER REFERENCES templates(id) ON DELETE SET NULL,
    version         TEXT NOT NULL DEFAULT '1.0.0',
    config_json     TEXT NOT NULL,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    actor           TEXT NOT NULL,
    action          TEXT NOT NULL CHECK (action IN (
                        'view', 'export', 'delete', 'rerun', 'import', 'share')),
    resource_type   TEXT NOT NULL CHECK (resource_type IN (
                        'experiment', 'template', 'tag')),
    resource_id     INTEGER NOT NULL,
    detail          TEXT,
    ip_address      TEXT,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS resource_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    timestamp       TIMESTAMP NOT NULL,
    gpu_util        REAL,
    gpu_mem_used_mb REAL,
    gpu_mem_total_mb REAL,
    cpu_util        REAL,
    mem_used_mb     REAL,
    disk_read_mb    REAL,
    disk_write_mb   REAL
);

CREATE TABLE IF NOT EXISTS comments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   INTEGER NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    author          TEXT NOT NULL,
    content         TEXT NOT NULL,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

INDEXES_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_experiments_status ON experiments(status);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_created ON experiments(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_git_commit ON experiments(git_commit);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_parent ON experiments(parent_id);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_source ON experiments(source);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_hash ON experiments(content_hash);",
    "CREATE INDEX IF NOT EXISTS idx_params_experiment ON parameters(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_params_key ON parameters(key);",
    "CREATE INDEX IF NOT EXISTS idx_metrics_experiment ON metrics(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_metrics_name ON metrics(name);",
    "CREATE INDEX IF NOT EXISTS idx_metrics_step ON metrics(experiment_id, step);",
    "CREATE INDEX IF NOT EXISTS idx_metrics_epoch ON metrics(experiment_id, epoch);",
    "CREATE INDEX IF NOT EXISTS idx_artifacts_experiment ON artifacts(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_exp_tags_experiment ON experiment_tags(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_exp_tags_tag ON experiment_tags(tag_id);",
    "CREATE INDEX IF NOT EXISTS idx_failure_exp ON failure_signatures(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_failure_category ON failure_signatures(category);",
    "CREATE INDEX IF NOT EXISTS idx_templates_parent ON templates(parent_template_id);",
    "CREATE INDEX IF NOT EXISTS idx_templates_source ON templates(source_experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_log(actor);",
    "CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);",
    "CREATE INDEX IF NOT EXISTS idx_audit_resource ON audit_log(resource_type, resource_id);",
    "CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_experiment ON resource_snapshots(experiment_id);",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_time ON resource_snapshots(experiment_id, timestamp);",
    "CREATE INDEX IF NOT EXISTS idx_comments_experiment ON comments(experiment_id);",
]


class ExperimentDB:
    """实验数据的异步 SQLite 存储层。"""

    def __init__(self, db_path: Path | str = "~/.expchron/experiments.db") -> None:
        self.db_path = Path(db_path).expanduser()
        self._db: aiosqlite.Connection | None = None

    async def init(self) -> None:
        """初始化数据库：创建目录、启用 WAL、建表。"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self.db_path))
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA foreign_keys=ON")
        await self._db.executescript(SCHEMA_SQL)
        for idx_sql in INDEXES_SQL:
            await self._db.execute(idx_sql)
        await self._db.execute(
            "INSERT OR IGNORE INTO schema_version (version) VALUES (?)",
            (SCHEMA_VERSION,),
        )
        await self._db.commit()

    async def close(self) -> None:
        """关闭数据库连接。"""
        if self._db:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Database not initialized. Call init() first.")
        return self._db

    # ── Experiment CRUD ────────────────────────────────────

    async def create_experiment(self, data: dict[str, Any]) -> int:
        """创建实验记录，返回 experiment_id。"""
        fields = [
            "name", "command", "working_dir",
            "git_commit", "git_branch", "git_dirty", "git_diff",
            "python_version", "packages", "gpu_name", "cuda_version",
            "status", "exit_code", "start_time", "end_time", "duration_sec",
            "stdout", "stderr", "peak_gpu_mem_mb", "notes", "summary",
            "source", "content_hash", "parent_id",
        ]
        present = {k: v for k, v in data.items() if k in fields and v is not None}
        cols = ", ".join(present.keys())
        placeholders = ", ".join(["?"] * len(present))
        cursor = await self.db.execute(
            f"INSERT INTO experiments ({cols}) VALUES ({placeholders})",
            list(present.values()),
        )
        await self.db.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def get_experiment(self, experiment_id: int) -> dict[str, Any] | None:
        """根据 ID 查询实验。"""
        cursor = await self.db.execute(
            "SELECT * FROM experiments WHERE id = ?", (experiment_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        columns = [d[0] for d in cursor.description]
        return dict(zip(columns, row))

    async def list_experiments(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
        tag: str | None = None,
        sort: str = "created_at",
        order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """分页列出实验，支持筛选和排序。"""
        where_clauses: list[str] = []
        params: list[Any] = []

        if status:
            where_clauses.append("e.status = ?")
            params.append(status)
        if search:
            where_clauses.append("(e.command LIKE ? OR e.name LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])
        if tag:
            where_clauses.append(
                "e.id IN (SELECT et.experiment_id FROM experiment_tags et "
                "JOIN tags t ON et.tag_id = t.id WHERE t.name = ?)"
            )
            params.append(tag)

        where = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""

        allowed_sort = {"created_at", "duration_sec", "status", "id"}
        sort_col = sort if sort in allowed_sort else "created_at"
        order_dir = "ASC" if order.lower() == "asc" else "DESC"

        # Count
        count_sql = f"SELECT COUNT(*) FROM experiments e{where}"
        cursor = await self.db.execute(count_sql, params)
        total = (await cursor.fetchone())[0]

        # Fetch
        query_sql = (
            f"SELECT e.* FROM experiments e{where} "
            f"ORDER BY e.{sort_col} {order_dir} LIMIT ? OFFSET ?"
        )
        cursor = await self.db.execute(query_sql, params + [limit, offset])
        rows = await cursor.fetchall()
        columns = [d[0] for d in cursor.description]
        experiments = [dict(zip(columns, row)) for row in rows]

        return experiments, total

    async def update_experiment(
        self, experiment_id: int, data: dict[str, Any]
    ) -> None:
        """更新实验字段。"""
        allowed = {
            "name", "notes", "status", "exit_code", "end_time", "duration_sec",
            "stdout", "stderr", "peak_gpu_mem_mb", "summary",
            "git_commit", "git_branch", "git_dirty", "git_diff",
            "python_version", "packages", "gpu_name", "cuda_version",
            "source", "content_hash", "parent_id",
        }
        updates = {k: v for k, v in data.items() if k in allowed}
        if not updates:
            return
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        await self.db.execute(
            f"UPDATE experiments SET {set_clause} WHERE id = ?",
            list(updates.values()) + [experiment_id],
        )
        await self.db.commit()

    async def delete_experiment(self, experiment_id: int) -> None:
        """删除实验记录。"""
        await self.db.execute("DELETE FROM experiments WHERE id = ?", (experiment_id,))
        await self.db.commit()

    # ── Parameter 操作 ─────────────────────────────────────

    async def add_parameter(
        self, experiment_id: int, key: str, value: str, source: str | None = None
    ) -> None:
        """写入一条参数。"""
        await self.db.execute(
            "INSERT OR REPLACE INTO parameters (experiment_id, key, value, source) VALUES (?, ?, ?, ?)",
            (experiment_id, key, value, source),
        )
        await self.db.commit()

    async def get_parameters(self, experiment_id: int) -> list[dict[str, Any]]:
        """获取实验的所有参数。"""
        cursor = await self.db.execute(
            "SELECT key, value, source FROM parameters WHERE experiment_id = ?",
            (experiment_id,),
        )
        rows = await cursor.fetchall()
        return [{"key": r[0], "value": r[1], "source": r[2]} for r in rows]

    # ── Metric 操作 ────────────────────────────────────────

    async def add_metric(
        self,
        experiment_id: int,
        name: str,
        value: float,
        step: int | None = None,
        epoch: int | None = None,
        timestamp: str | None = None,
    ) -> None:
        """写入一条指标。"""
        await self.db.execute(
            "INSERT INTO metrics (experiment_id, name, value, step, epoch, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            (experiment_id, name, value, step, epoch, timestamp),
        )

    async def flush_metrics(self) -> None:
        """批量提交指标写入。"""
        await self.db.commit()

    async def get_metrics(
        self,
        experiment_id: int,
        *,
        name: str | None = None,
        start_step: int | None = None,
        end_step: int | None = None,
    ) -> list[dict[str, Any]]:
        """获取实验指标，支持按名称和步数范围过滤。"""
        where = ["experiment_id = ?"]
        params: list[Any] = [experiment_id]
        if name:
            where.append("name = ?")
            params.append(name)
        if start_step is not None:
            where.append("step >= ?")
            params.append(start_step)
        if end_step is not None:
            where.append("step <= ?")
            params.append(end_step)
        sql = f"SELECT step, name, value, epoch, timestamp FROM metrics WHERE {' AND '.join(where)} ORDER BY step"
        cursor = await self.db.execute(sql, params)
        rows = await cursor.fetchall()
        return [
            {"step": r[0], "name": r[1], "value": r[2], "epoch": r[3], "timestamp": r[4]}
            for r in rows
        ]

    async def get_metric_names(self, experiment_id: int) -> list[str]:
        """获取实验的所有指标名称列表。"""
        cursor = await self.db.execute(
            "SELECT DISTINCT name FROM metrics WHERE experiment_id = ? ORDER BY name",
            (experiment_id,),
        )
        rows = await cursor.fetchall()
        return [r[0] for r in rows]

    async def get_final_metric_value(
        self, experiment_id: int, metric_name: str
    ) -> float | None:
        """获取实验指定指标的最终值（按 step 倒序取第一条）。"""
        cursor = await self.db.execute(
            "SELECT value FROM metrics WHERE experiment_id = ? AND name = ? "
            "ORDER BY COALESCE(step, 0) DESC, rowid DESC LIMIT 1",
            (experiment_id, metric_name),
        )
        row = await cursor.fetchone()
        return row[0] if row else None

    async def get_all_final_metric_values(
        self, metric_name: str
    ) -> list[tuple[int, float]]:
        """获取所有实验的指定指标最终值，返回 (experiment_id, value) 列表。"""
        sql = """
            SELECT m.experiment_id, m.value
            FROM metrics m
            INNER JOIN (
                SELECT experiment_id, MAX(COALESCE(step, 0)) AS max_step
                FROM metrics
                WHERE name = ?
                GROUP BY experiment_id
            ) latest
            ON m.experiment_id = latest.experiment_id
               AND COALESCE(m.step, 0) = latest.max_step
            WHERE m.name = ?
            GROUP BY m.experiment_id
        """
        cursor = await self.db.execute(sql, (metric_name, metric_name))
        rows = await cursor.fetchall()
        return [(r[0], r[1]) for r in rows]

    # ── Tag 操作 ───────────────────────────────────────────

    async def add_tag(self, experiment_id: int, tag: str, color: str | None = None) -> None:
        """为实验添加标签（自动创建标签）。"""
        await self.db.execute(
            "INSERT OR IGNORE INTO tags (name, color) VALUES (?, ?)",
            (tag, color),
        )
        cursor = await self.db.execute("SELECT id FROM tags WHERE name = ?", (tag,))
        tag_id = (await cursor.fetchone())[0]
        await self.db.execute(
            "INSERT OR IGNORE INTO experiment_tags (experiment_id, tag_id) VALUES (?, ?)",
            (experiment_id, tag_id),
        )
        await self.db.commit()

    async def remove_tag(self, experiment_id: int, tag: str) -> None:
        """移除实验标签。"""
        await self.db.execute(
            "DELETE FROM experiment_tags WHERE experiment_id = ? AND tag_id = (SELECT id FROM tags WHERE name = ?)",
            (experiment_id, tag),
        )
        await self.db.commit()

    async def list_tags(self) -> list[dict[str, Any]]:
        """列出所有标签。"""
        cursor = await self.db.execute("SELECT id, name, color FROM tags ORDER BY name")
        rows = await cursor.fetchall()
        return [{"id": r[0], "name": r[1], "color": r[2]} for r in rows]

    async def get_tags_for_experiment(self, experiment_id: int) -> list[dict[str, Any]]:
        """获取实验关联的标签。"""
        cursor = await self.db.execute(
            "SELECT t.id, t.name, t.color FROM experiment_tags et "
            "JOIN tags t ON et.tag_id = t.id WHERE et.experiment_id = ?",
            (experiment_id,),
        )
        rows = await cursor.fetchall()
        return [{"id": r[0], "name": r[1], "color": r[2]} for r in rows]

    # ── Stats ──────────────────────────────────────────────

    async def get_stats(self) -> dict[str, Any]:
        """获取统计概览。"""
        cursor = await self.db.execute("SELECT COUNT(*) FROM experiments")
        total = (await cursor.fetchone())[0]

        cursor = await self.db.execute(
            "SELECT status, COUNT(*) FROM experiments GROUP BY status"
        )
        by_status = {r[0]: r[1] for r in await cursor.fetchall()}

        cursor = await self.db.execute(
            "SELECT AVG(duration_sec) FROM experiments WHERE duration_sec IS NOT NULL"
        )
        avg_duration = (await cursor.fetchone())[0] or 0.0

        return {
            "total_experiments": total,
            "by_status": by_status,
            "avg_duration_sec": round(avg_duration, 1),
        }

    # ── Audit Log ──────────────────────────────────────────

    async def add_audit(
        self,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: int,
        detail: str | None = None,
        ip_address: str | None = None,
    ) -> None:
        """记录审计日志。"""
        await self.db.execute(
            "INSERT INTO audit_log (actor, action, resource_type, resource_id, detail, ip_address) VALUES (?, ?, ?, ?, ?, ?)",
            (actor, action, resource_type, resource_id, detail, ip_address),
        )
        await self.db.commit()

    async def get_lineage(
        self,
        *,
        commit: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """查询实验谱系数据：返回所有参与谱系关系的实验（含根节点和子节点）。

        通过 parent_id 链追溯，用 Python 递归构建树。
        """
        where: list[str] = []
        params: list[Any] = []
        if commit:
            where.append("git_commit LIKE ?")
            params.append(f"{commit}%")

        # 1) 获取所有有 parent_id 的实验
        child_where = " AND ".join(where) if where else "1=1"
        cursor = await self.db.execute(
            f"SELECT id, parent_id FROM experiments WHERE parent_id IS NOT NULL AND {child_where}",
            params,
        )
        child_rows = await cursor.fetchall()
        if not child_rows:
            return []

        # 2) 收集所有相关 ID（子节点 + 父节点）
        related_ids: set[int] = set()
        for child_id, parent_id in child_rows:
            related_ids.add(child_id)
            related_ids.add(parent_id)

        # 3) 如果有 commit 过滤，只保留匹配 commit 的子树
        if commit:
            cursor = await self.db.execute(
                "SELECT id FROM experiments WHERE git_commit LIKE ?",
                (f"{commit}%",),
            )
            commit_ids = {r[0] for r in await cursor.fetchall()}
            # 只保留 commit 匹配的实验及其直接父链
            filtered: set[int] = set()
            for cid in commit_ids & related_ids:
                node_id: int | None = cid
                while node_id is not None:
                    filtered.add(node_id)
                    cursor = await self.db.execute(
                        "SELECT parent_id FROM experiments WHERE id = ?",
                        (node_id,),
                    )
                    row = await cursor.fetchone()
                    node_id = row[0] if row else None
            # 同时保留这些节点的所有后代
            children_map: dict[int, list[int]] = {}
            for cid, pid in child_rows:
                children_map.setdefault(pid, []).append(cid)
            queue = list(filtered)
            while queue:
                nid = queue.pop()
                for child in children_map.get(nid, []):
                    if child not in filtered:
                        filtered.add(child)
                        queue.append(child)
            related_ids = filtered

        if not related_ids:
            return []

        # 4) 批量查询所有相关实验
        id_list = sorted(related_ids)[:limit]
        placeholders = ",".join(["?"] * len(id_list))
        cursor = await self.db.execute(
            f"SELECT id, name, status, duration_sec, parent_id, git_commit, created_at "
            f"FROM experiments WHERE id IN ({placeholders}) ORDER BY created_at ASC",
            id_list,
        )
        rows = await cursor.fetchall()
        return [
            {
                "id": r[0], "name": r[1], "status": r[2],
                "duration_sec": r[3], "parent_id": r[4],
                "git_commit": r[5], "created_at": r[6],
            }
            for r in rows
        ]

    async def get_audit(
        self,
        *,
        since: str | None = None,
        until: str | None = None,
        action: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """查询审计日志。"""
        where: list[str] = []
        params: list[Any] = []
        if since:
            where.append("created_at >= ?")
            params.append(since)
        if until:
            where.append("created_at <= ?")
            params.append(until)
        if action:
            where.append("action = ?")
            params.append(action)
        clause = " WHERE " + " AND ".join(where) if where else ""
        cursor = await self.db.execute(
            f"SELECT * FROM audit_log{clause} ORDER BY created_at DESC LIMIT ?",
            params + [limit],
        )
        rows = await cursor.fetchall()
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in rows]

    # ── Template CRUD ─────────────────────────────────────

    async def create_template(
        self,
        name: str,
        config_json: str,
        *,
        description: str | None = None,
        source_experiment_id: int | None = None,
        parent_template_id: int | None = None,
        version: str = "1.0.0",
    ) -> int:
        """创建模板，返回 template_id。"""
        cursor = await self.db.execute(
            "INSERT INTO templates (name, description, source_experiment_id, parent_template_id, version, config_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, description, source_experiment_id, parent_template_id, version, config_json),
        )
        await self.db.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def get_template(self, template_id: int) -> dict[str, Any] | None:
        """根据 ID 查询模板。"""
        cursor = await self.db.execute(
            "SELECT * FROM templates WHERE id = ?", (template_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        columns = [d[0] for d in cursor.description]
        return dict(zip(columns, row))

    async def list_templates(self) -> list[dict[str, Any]]:
        """列出所有模板。"""
        cursor = await self.db.execute(
            "SELECT * FROM templates ORDER BY created_at DESC"
        )
        rows = await cursor.fetchall()
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in rows]

    async def fork_template(
        self, template_id: int, new_name: str, *, new_version: str = "1.0.0"
    ) -> int:
        """Fork 一个模板，返回新模板 ID。"""
        source = await self.get_template(template_id)
        if source is None:
            raise ValueError(f"模板 #{template_id} 不存在")
        cursor = await self.db.execute(
            "INSERT INTO templates (name, description, source_experiment_id, parent_template_id, version, config_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                new_name,
                source.get("description"),
                source.get("source_experiment_id"),
                template_id,
                new_version,
                source["config_json"],
            ),
        )
        await self.db.commit()
        return cursor.lastrowid  # type: ignore[return-value]
