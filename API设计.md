# ExpChronicle API 设计

> 版本: v0.1 | 日期: 2026-05-28

## 基础信息

- **Base URL**: `http://localhost:8501/api`
- **格式**: JSON
- **启动**: `expchron web [--port 8501]`

---

## 页面路由

| 方法 | 路由 | 说明 |
|------|------|------|
| GET | `/` | 实验列表页 |
| GET | `/experiment/<id>` | 实验详情页 |
| GET | `/compare` | 实验对比页（query: `?ids=1,2,3`） |
| GET | `/insights` | 数据洞察页（参数-指标相关性） |
| GET | `/lineage` | 实验谱系页（Git-aware 演化图谱） |
| GET | `/monitor` | 健康看板页（运行中实验资源监控） |
| GET | `/explore` | 参数探索页（3D 参数空间可视化） |
| GET | `/river` | 实验河流图（Streamgraph 指标演化） |

---

## API 端点

### 实验列表

```
GET /api/experiments
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `status` | string | 筛选状态：`running` / `success` / `failed` |
| `limit` | int | 返回数量，默认 50 |
| `offset` | int | 分页偏移，默认 0 |
| `sort` | string | 排序字段：`created_at` / `duration_sec` / `status` |
| `order` | string | `asc` / `desc`，默认 `desc` |
| `search` | string | 搜索命令或名称（模糊匹配） |
| `param_key` | string | 按参数名筛选 |
| `param_value` | string | 按参数值筛选（需配合 param_key） |
| `tag` | string | 按标签名筛选 |

**响应**：

```json
{
  "total": 150,
  "experiments": [
    {
      "id": 42,
      "name": "resnet50-lr0.001",
      "source": "run",
      "command": "python train.py --lr 0.001 --epochs 100",
      "status": "success",
      "exit_code": 0,
      "git_commit": "a1b2c3d",
      "git_branch": "main",
      "git_dirty": false,
      "duration_sec": 2732.5,
      "start_time": "2026-05-28T10:00:00",
      "created_at": "2026-05-28T10:00:00",
      "parameter_count": 8,
      "metric_count": 200,
      "tags": [
        {"id": 1, "name": "baseline", "color": "#4CAF50"}
      ]
    }
  ]
}
```

---

### 实验详情

```
GET /api/experiments/<id>
```

**响应**：

```json
{
  "id": 42,
  "name": "resnet50-lr0.001",
  "source": "run",
  "command": "python train.py --lr 0.001 --epochs 100",
  "working_dir": "/home/user/project",
  "git": {
    "commit": "a1b2c3d4e5f6789...",
    "branch": "main",
    "dirty": false,
    "diff": "diff --git a/train.py b/train.py\n..."
  },
  "environment": {
    "python": "3.11.5",
    "packages": {"torch": "2.1.0", "numpy": "1.25.2"},
    "gpu": "NVIDIA RTX 4090",
    "cuda": "12.1"
  },
  "parameters": [
    {"key": "lr", "value": "0.001", "source": "argparse"},
    {"key": "epochs", "value": "100", "source": "argparse"},
    {"key": "batch_size", "value": "32", "source": "argparse"}
  ],
  "metrics": [
    {"step": 1, "epoch": 1, "name": "loss", "value": 2.302, "timestamp": "2026-05-28T10:00:01"},
    {"step": 2, "epoch": 1, "name": "loss", "value": 1.856, "timestamp": "2026-05-28T10:00:02"}
  ],
  "tags": [
    {"id": 1, "name": "baseline", "color": "#4CAF50"},
    {"id": 2, "name": "resnet", "color": "#2196F3"}
  ],
  "failure_signatures": [],
  "artifacts": [
    {"path": "checkpoints/model_best.pt", "description": "best model", "size_bytes": 104857600}
  ],
  "timing": {
    "start": "2026-05-28T10:00:00",
    "end": "2026-05-28T10:45:32",
    "duration_sec": 2732.5
  },
  "status": "success",
  "exit_code": 0,
  "peak_gpu_mem_mb": 8192.0,
  "stdout": "Epoch 1/100 - loss: 2.302...\n...",
  "stderr": "",
  "notes": ""
}
```

> **字段映射约定**：数据库存储为扁平字段（`git_commit`, `git_branch`, `git_dirty`, `git_diff`），API 响应层转换为嵌套结构（`git.commit` 等）。`timing` 对象同理（`start_time`/`end_time`/`duration_sec` → `timing.start`/`timing.end`/`timing.duration_sec`）。此映射由 Web 层 `routes.py` 负责。

---

### 更新实验名称/备注

```
PATCH /api/experiments/<id>
```

**请求体**：

```json
{
  "name": "resnet50-best-run",
  "notes": "这个实验 beat baseline 了，lr 要记住"
}
```

---

### 删除实验

```
DELETE /api/experiments/<id>
```

**响应**：`204 No Content`

---

### 实验对比

```
GET /api/compare?ids=1,2,3
```

**响应**：

```json
{
  "experiments": [
    {"id": 1, "name": "exp-1", "parameters": {...}, "metrics": {...}},
    {"id": 2, "name": "exp-2", "parameters": {...}, "metrics": {...}},
    {"id": 3, "name": "exp-3", "parameters": {...}, "metrics": {...}}
  ],
  "parameter_diff": {
    "lr": {"1": "0.001", "2": "0.01", "3": "0.001", "differs": true},
    "epochs": {"1": "100", "2": "100", "3": "100", "differs": false},
    "batch_size": {"1": "32", "2": "64", "3": "32", "differs": true}
  },
  "metric_names": ["loss", "accuracy", "val_loss", "val_accuracy"]
}
```

---

### 获取指标数据（图表用）

```
GET /api/experiments/<id>/metrics?name=loss
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `name` | string | 指标名，必填 |
| `start_step` | int | 起始步数 |
| `end_step` | int | 结束步数 |

**响应**：

```json
{
  "name": "loss",
  "data": [
    {"step": 1, "value": 2.302, "timestamp": "2026-05-28T10:00:01"},
    {"step": 2, "value": 1.856, "timestamp": "2026-05-28T10:00:02"}
  ]
}
```

---

### 批量获取多实验指标（对比图用）

```
GET /api/metrics/compare?ids=1,2,3&name=loss
```

**响应**：

```json
{
  "name": "loss",
  "experiments": {
    "1": [{"step": 1, "value": 2.302}, {"step": 2, "value": 1.856}],
    "2": [{"step": 1, "value": 2.298}, {"step": 2, "value": 1.901}],
    "3": [{"step": 1, "value": 2.305}, {"step": 2, "value": 1.823}]
  }
}
```

---

### 导出实验

```
GET /api/export?ids=1,2,3&format=json
```

**响应**：下载 ZIP 文件，内含每个实验的 JSON 文件。

---

### 统计概览

```
GET /api/stats
```

**响应**：

```json
{
  "total_experiments": 150,
  "by_status": {"success": 120, "failed": 25, "running": 5},
  "avg_duration_sec": 1823.5,
  "top_parameters": [
    {"key": "lr", "values": ["0.001", "0.01", "0.0001"]},
    {"key": "batch_size", "values": ["32", "64"]}
  ],
  "recent_activity": {
    "today": 5,
    "this_week": 23,
    "this_month": 89
  }
}
```

---

### 标签管理

```
GET    /api/tags                          # 列出所有标签
POST   /api/tags                          # 创建标签
POST   /api/experiments/<id>/tags         # 给实验添加标签
DELETE /api/experiments/<id>/tags/<tag_id> # 移除标签
```

**创建标签请求体**：

```json
{
  "name": "baseline",
  "color": "#4CAF50"
}
```

---

### 实验复现

```
POST /api/experiments/<id>/rerun
```

**请求体**（可选）：

```json
{
  "overrides": {"lr": "0.0005", "epochs": "200"}
}
```

**响应**（跨平台：根据 `sys.platform` 生成对应脚本）：

```json
{
  "command": "python train.py --lr 0.0005 --epochs 200",
  "git_checkout": "a1b2c3d",
  "platform": "posix",
  "script": "#!/bin/bash\ngit checkout a1b2c3d\npip install -r requirements.txt\npython train.py --lr 0.0005 --epochs 200"
}
```

---

### 数据洞察

```
GET /api/insights
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `metric` | string | 指定分析的指标名，默认 `accuracy` |
| `min_experiments` | int | 最少实验数阈值，默认 3（低于此值返回 422） |

**错误场景**：`422 Unprocessable Entity` — 实验数量不足，无法计算相关性。

**响应**：

```json
{
  "parameter_importance": [
    {"param": "lr", "metric": "accuracy", "correlation": -0.82, "optimal_range": "0.0005-0.002"},
    {"param": "batch_size", "metric": "accuracy", "correlation": 0.15, "optimal_range": "32-64"}
  ],
  "failure_summary": [
    {"category": "oom", "count": 12, "last_seen": "2026-05-28"},
    {"category": "nan_loss", "count": 5, "last_seen": "2026-05-27"}
  ]
}
```

---

### 实验谱系

```
GET /api/lineage
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `commit` | string | 按 commit hash 过滤 |
| `since` | string | 起始时间（ISO 8601） |
| `until` | string | 结束时间（ISO 8601） |
| `tag` | string | 按标签筛选 |
| `limit` | int | 最大节点数，默认 100 |

**响应**：

```json
{
  "nodes": [
    {"id": 42, "commit": "a1b2c3d", "branch": "main", "status": "success"},
    {"id": 45, "commit": "a1b2c3d", "branch": "main", "status": "success", "parent_id": 42}
  ],
  "edges": [
    {"from": 42, "to": 45, "type": "rerun", "diff_params": {"lr": ["0.001", "0.0005"]}}
  ]
}
```

---

### 实验模板

```
GET    /api/templates                          # 列出所有模板
POST   /api/templates                          # 从实验创建模板
GET    /api/templates/<id>                     # 获取模板详情
DELETE /api/templates/<id>                     # 删除模板
POST   /api/templates/<id>/fork                # Fork 模板并可选覆盖参数
```

**创建模板请求体**：

```json
{
  "experiment_id": 42,
  "name": "resnet50-baseline",
  "description": "ResNet50 基线配置"
}
```

**Fork 模板请求体**（可选）：

```json
{
  "overrides": {"lr": "0.0005"},
  "name": "resnet50-tuned"
}
```

**模板详情响应**：

```json
{
  "id": 1,
  "name": "resnet50-baseline",
  "description": "ResNet50 基线配置",
  "version": "1.0.0",
  "source_experiment_id": 42,
  "parent_template_id": null,
  "config": {
    "command": "python train.py --lr 0.001 --epochs 100",
    "parameters": {"lr": "0.001", "epochs": "100"},
    "env_requirements": {"torch": ">=2.0", "numpy": ">=1.24"},
    "git_commit": "a1b2c3d"
  },
  "created_at": "2026-05-28T12:00:00",
  "updated_at": "2026-05-28T12:00:00"
}
```

---

### 3D 参数空间探索

```
GET /api/explore
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `x` | string | X 轴参数名，必填 |
| `y` | string | Y 轴参数名，必填 |
| `z` | string | Z 轴参数名，可选（缺省为 2D） |
| `color` | string | 颜色映射指标名，默认 `accuracy` |
| `status` | string | 筛选状态 |

**响应**：

```json
{
  "points": [
    {"id": 42, "x": 0.001, "y": 32, "z": 100, "color_value": 0.95, "status": "success"},
    {"id": 45, "x": 0.01, "y": 64, "z": 50, "color_value": 0.87, "status": "success"}
  ],
  "axes": {"x": "lr", "y": "batch_size", "z": "epochs"},
  "color_metric": "accuracy",
  "color_range": [0.82, 0.95]
}
```

---

### 贝叶斯参数推荐

```
POST /api/suggest
```

**请求体**：

```json
{
  "metric": "accuracy",
  "direction": "maximize",
  "budget": 5,
  "param_space": {
    "lr": {"type": "log_uniform", "low": 0.0001, "high": 0.1},
    "batch_size": {"type": "choice", "values": [16, 32, 64, 128]},
    "epochs": {"type": "int", "low": 50, "high": 200}
  }
}
```

**响应**：

```json
{
  "suggestions": [
    {"lr": 0.00052, "batch_size": 64, "epochs": 120, "expected_improvement": 0.03, "confidence": 0.85},
    {"lr": 0.00078, "batch_size": 32, "epochs": 150, "expected_improvement": 0.02, "confidence": 0.72}
  ],
  "model_score": 0.91,
  "experiments_used": 25
}
```

**错误场景**：`422 Unprocessable Entity` — 实验数量不足（< 5），返回拉丁超立方采样建议。

---

### 论文引用生成

```
GET /api/cite?ids=1,2,3&format=bibtex
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `ids` | string | 实验 ID 列表，逗号分隔，必填 |
| `format` | string | 输出格式：`bibtex` / `latex` / `markdown`，必填 |

**响应（bibtex）**：

```json
{
  "format": "bibtex",
  "content": "@misc{exp42,\n  title={ExpChronicle Experiment #42: resnet50-lr0.001},\n  author={ExpChronicle},\n  year={2026},\n  note={commit: a1b2c3d, lr=0.001, epochs=100}\n}"
}
```

**响应（markdown）**：

```json
{
  "format": "markdown",
  "content": "| ID | Name | lr | epochs | accuracy |\n|----|------|----|--------|----------|\n| 42 | resnet50-lr0.001 | 0.001 | 100 | 0.95 |"
}
```

---

### 自然语言查询

```
POST /api/ask
```

**请求体**：

```json
{
  "query": "上周 lr 小于 0.001 且 accuracy 超过 0.95 的实验"
}
```

**响应**：

```json
{
  "answer": "找到 3 个符合条件的实验",
  "sql": "SELECT * FROM experiments e JOIN parameters p ON e.id = p.experiment_id WHERE p.key = 'lr' AND CAST(p.value AS REAL) < 0.001 AND e.created_at > '2026-05-21'",
  "experiments": [
    {"id": 42, "name": "resnet50-lr0.001", "status": "success"}
  ]
}
```

**错误场景**：`422` — 无法解析查询；`503` — LLM 服务不可用。

---

### 审计日志

```
GET /api/audit
```

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `since` | string | 起始时间（ISO 8601） |
| `until` | string | 结束时间（ISO 8601） |
| `action` | string | 筛选操作类型 |
| `actor` | string | 筛选操作者 |
| `format` | string | 输出格式：`json` / `csv`，默认 `json` |

**响应**：

```json
{
  "total": 150,
  "entries": [
    {
      "id": 1,
      "actor": "cli",
      "action": "export",
      "resource_type": "experiment",
      "resource_id": 42,
      "detail": "format=json",
      "ip_address": null,
      "created_at": "2026-05-28T12:00:00"
    }
  ]
}
```

---

## 错误响应

统一格式：

```json
{
  "error": "Experiment not found",
  "detail": "No experiment with id=999"
}
```

| HTTP 状态码 | 说明 |
|-------------|------|
| 200 | 成功 |
| 201 | 创建成功 |
| 204 | 删除成功 |
| 400 | 请求参数错误 |
| 404 | 资源不存在 |
| 500 | 服务器内部错误 |

---

## 实时更新（SSE）

实验运行中时，通过 Server-Sent Events 推送实时日志：

```
GET /api/experiments/<id>/stream
```

**事件格式**：

```
event: log
data: {"type": "stdout", "line": "Epoch 1/100 - loss: 2.302"}

event: metric
data: {"name": "loss", "value": 2.302, "step": 1}

event: status
data: {"status": "success", "exit_code": 0}

event: done
data: {}
```

用于 Web Dashboard 实时刷新运行中的实验状态。
