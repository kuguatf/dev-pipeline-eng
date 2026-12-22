# CLI 参考

> 入口：`pipeline.py`（也可 `PYTHONPATH=src python3 -m pipeline_eng.cli`）
> 默认 `--dir docs/pipeline`，相对当前工作目录。所有写操作都应通过 CLI；不要让 agent 直接编辑 `state.json` / `audit.jsonl`。

## 1. 全局参数

```bash
peng [--dir <流水线目录>] [--project-root <项目根>] [--json] <子命令> ...
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--dir` | `docs/pipeline` | 流水线目录，内含 `state.json`、`audit.jsonl`、产物文件 |
| `--project-root` | `--dir` 的上两级 | L2/L3 命令执行目录，也是审计中的项目根 |
| `--json` | 关闭 | 强制 JSON 输出；主要影响 `render`、`ac list`、`draft list`、`tickets` |

**位置要求**：全局参数必须写在子命令之前，例如：

```bash
peng --json --dir docs/pipeline status
```

`--dir` 写在子命令后面通常会报 `unrecognized arguments`。`init` 另有自己的 `--project-root` 参数，推荐直接写在 `init` 后面：

```bash
peng --dir docs/pipeline init --project-root .
```

## 2. 命令总览

| 命令 | 用途 | 是否写状态 |
|---|---|---|
| `init` | 初始化 `state.json` + `audit.jsonl` | 是 |
| `status` | 机器可读状态、合法目标、闸门、覆盖率、审计 | 否 |
| `next` | 给 agent 的下一步动作 | 否 |
| `render` | 人可读状态卡 | 否 |
| `ac add/list/coverage` | AC 登记、查看、覆盖度 | `add` 是 |
| `gate approve/waive` | 闸门通过/豁免 | 是 |
| `transition` | 阶段转移与回流计数 | 是 |
| `stamp` | 计算产物 sha256 | 是 |
| `validate` | L1/L2/L3 校验 | 追加审计，不改阶段 |
| `invalidate` | 按 AC 计算失效产物并清空哈希 | 是 |
| `audit verify/tail` | 审计链校验/查看 | 否 |
| `draft create/list/promote/discard` | 闸门等待期草案 | `create`/`promote`/`discard` 写文件，`promote` 自动 stamp |
| `tickets plan` | ticket DAG 分层、关键路径、加速比 | 否 |

## 3. 命令详情

### `init`

```bash
peng --dir docs/pipeline --project-root . init
peng --dir docs/pipeline init --project-root . --force
```

- 创建目录、`state.json`、`audit.jsonl`，初始阶段为 `1`。
- 已存在 `state.json` 且没有 `--force`：`[ALREADY_INIT]`，退出码 2。
- `--force` 只重建 `state.json`，**保留并续接已有审计链**；不会删除产物文件。
- 想彻底重来，先备份/移走整个 `docs/pipeline`，不要只反复 `--force`。

输出：

```json
{"ok": true, "state": ".../docs/pipeline/state.json", "stage": "1"}
```

### `status`

```bash
peng --dir docs/pipeline status
peng --json --dir docs/pipeline status
```

默认就是 JSON。关键字段：

| 字段 | 含义 |
|---|---|
| `stage` / `stage_name` | 当前阶段及名称 |
| `stage_status` | `in_progress` / `blocked_on_gate` / `done` |
| `legal_targets` | 当前状态机允许的下一步（可能包含多个回流目标） |
| `gate_blocker` | 当前阻塞的前进闸门号；无则 `null` |
| `gates` | 每个闸门的 `status/by/scope/evidence` |
| `acs` / `artifacts` / `drafts` | 数量 |
| `stale_artifacts` | 文件缺失、空哈希或内容已变的产物（`path/reason`） |
| `coverage` | AC 覆盖度，含孤立 AC |
| `backflow` | 每边、全局、设计回边计数 |
| `audit_chain` | `audit verify` 结果 |
| `graph_problems` | 悬空 AC 指针、未知 AC 等图问题 |

### `next`

```bash
peng --dir docs/pipeline next
```

只返回**一个**建议动作，适合 agent 循环：

```json
{"stage":"1","blocked":true,"action":"await_gate","gate":1,"message":"..."}
```

可能值：

| `action` | 条件 | 下一步 |
|---|---|---|
| `await_gate` | 当前阶段有未通过的闸门 | 展示证据，等用户确认后 `gate approve` |
| `transition` | 无阻塞闸门且有合法目标 | `validate --level L1` 后 `transition --to <to>` |
| `done` | 无合法目标、无阻塞闸门 | 已到终态 |

注意：`next` 只取 `legal_targets[0]`。像阶段 6 同时允许 `7 / 3 / 4b`，`next` 会优先给 `7`；如果需要回退，请读 `status.legal_targets` 并明确选目标。`next` 发现失效产物时会附带 `stale_artifacts`，但不会自动 `stamp`。

### `render`

```bash
peng --dir docs/pipeline render
peng --json --dir docs/pipeline render
```

默认输出人可读状态卡；加 `--json` 输出 `{"render": "..."}`。适合贴到 issue 或让用户快速看阶段、闸门、覆盖率。

### `ac`

```bash
peng --dir docs/pipeline ac add \
  --id US1-AC1 --text "用户可创建待办" \
  --derived 02-architecture.md#5 04-tests.md#覆盖映射

peng --dir docs/pipeline ac list
peng --dir docs/pipeline ac coverage
```

- AC ID 必须匹配 `US\d+-AC\d+`，如 `US1-AC1`、`US12-AC3`。
- `--derived` 是 `产物路径#章节` 指针；`#` 后只用于人读，失效计算只取 `#` 前的路径。
- 同 ID 再次 `add` 会覆盖旧记录，不会报重复；改 AC 文本前先确认影响范围。
- `source` 固定为 `00-requirements.md#验收标准`；当前 CLI 没有修改 `status` / `covers` 的命令。
- `ac coverage` 返回 `total_acs`、`covered_acs`、`orphan_acs`、`coverage_pct`。

### `gate`

```bash
peng --dir docs/pipeline gate approve --gate 1 --by alice \
  --evidence 00-requirements.md --scope "闸门1当次确认"

peng --dir docs/pipeline gate waive --gate 1 --by alice \
  --reason "需求已线下确认" --evidence 00-requirements.md
```

`approve` 必填 `--gate`、`--by`、至少一个 `--evidence`；`--scope` 在当前 CLI 中可省略，但 L1 的 gate-evidence 校验要求非空，**实际使用必须写**。

`waive` 必填 `--gate`、`--by`；`--reason` / `--evidence` 建议都写。状态机不会因 `waive` 缺少证据而拒绝，但 L1 会把 `waived` 且无证据/无 scope 的闸门判失败。`waive` 的 `scope` 会写成 `waived: <reason>`。

- 已 `approved` 的闸门再次 `approve`：`[GATE_ALREADY_APPROVED]`。
- 闸门通过不会自动推进阶段，仍需 `transition`。
- `waived` 也可再次 `approve`（当前未禁止）。

### `transition`

```bash
peng --dir docs/pipeline transition --to 2
peng --dir docs/pipeline transition --to 3 --force   # 仅测试
```

- 只能走 `state_machine.py` 显式转移表里的边，否则 `[ILLEGAL_TRANSITION]`。
- **前进**受闸门阻塞：`[GATE_BLOCKED]`；**回流**不受闸门阻塞。
- 回流会计数：普通边每边 ≤3、全局 ≤6；设计回边 `4a->3` 单独 ≤3 且不计全局；`4b->4b` 自环按普通边计数。
- 跨闸门回流会把目标之后的已批准闸门重置为 `pending`；设计回边 `4a->3` 有特权，不重置闸门。
- `--force` 绕过闸门和回流上限，仅供测试；正常流程不要用。

### `stamp`

```bash
peng --dir docs/pipeline stamp 00-requirements.md
peng --dir docs/pipeline stamp
```

- 路径是**位置参数**，相对于 `--dir`；不是 `--path`。
- 不带路径时，重算 `state.artifacts` 已知的所有产物；不自动发现新文件。
- 文件不存在：`[ARTIFACT_MISSING]`，退出码 2。
- 新登记产物只有 `path` 和 `hash`，`stage/covers` 为空；需要覆盖关系时用库调用或维护脚本补 `Artifact.covers`。

### `validate`

```bash
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline validate --level L2
peng --dir docs/pipeline validate --level L3 --golden golden/
peng --dir docs/pipeline validate --level all --golden golden/
```

默认 `--level L1`。`--stage` 只改报告里的阶段标签，不改变校验器选择。

L1：

| 检查 | 内容 |
|---|---|
| `state-schema` | 阶段、AC ID、闸门状态枚举 |
| `artifact-hash` | 产物是否存在；空哈希视为未登记；哈希不一致视为 stale |
| `ac-uniqueness` | `covers` 是否引用未知 AC；`derived` 是否空/重复 |
| `gate-evidence` | `approved/waived` 闸门必须有 `by/evidence/scope` |

L2：

- 读取 `state.env.commands.build / test / health`，在 `project_root` 下用 shell 执行。
- `build` / `test` 超时 180s；`health` 超时 30s。
- `health` 命令必须包含 `--max-time` 或 `-m `，否则直接失败；stdout 为空或 2xx/3xx 才算通过。
- 未声明命令即失败，不会跳过。

L3：

- `golden-screenshot`：`pipeline_dir/shots/**/*.png` 与 `--golden` 下同名文件做 **sha256 精确比对**；不是像素级感知比对。
- 未传 `--golden`、目录不存在、无截图、缺基线都算失败；不会自动跳过。
- `viewport-breakpoints`：扫描 `project_root` 下前 20 个 `.css`，要求存在 `1280px` 和 `375px` 的 `@media` 断点。

退出码：报告 `ok=false` 时退出 1；其他状态/文件错误退出 2。

### `invalidate`

```bash
peng --dir docs/pipeline invalidate --ac US1-AC1 US2-AC1
```

- 按 AC 的 `derived` 指针 + 产物 `covers` 并集计算受影响产物。
- 跳过 `00-*`（需求是变化源，不失效自身）。
- 对已登记的受影响产物清空 `hash`（保留记录），下一次 L1 会报“未登记哈希或哈希失效”。
- 输出 `affected` 列表；未登记的路径也会出现在列表里，但没有 hash 可清。

### `audit`

```bash
peng --dir docs/pipeline audit verify
peng --dir docs/pipeline audit tail --n 5
```

- 每条记录包含 `seq/prev_hash/event/payload/ts/hash`，`hash=sha256(canonical_json(除 hash 外字段))`。
- 改历史记录、删行、改 `seq`、改 `prev_hash` 都会在 `audit verify` 中报 `broken_at`。
- `audit tail` 默认 10 条。

### `draft`

```bash
peng --dir docs/pipeline draft create --name arch-draft \
  --content "# 架构草案\n..." --target 02-architecture.md
peng --dir docs/pipeline draft list
peng --dir docs/pipeline draft promote --name arch-draft --gate 2
peng --dir docs/pipeline draft discard --name arch-draft
```

- 草案写入 `drafts/<name>.md`，头部带 `DRAFT` 与 `DRAFT-META`；不进入正式产物哈希，不推进状态。
- `promote` 要求目标闸门已 `approved`，否则 `[DRAFT_GATE_BLOCKED]`。
- `promote` 会去掉 DRAFT 头，写到 `--target` 指定的正式路径；**同名目标会被覆盖**。
- 当前 CLI 的 `promote` 会自动对目标执行 `stamp` 并返回 `hash`；草案文件保留，确认后可 `discard`。
- `create` 没有 `--file` / stdin，正文通过 `--content` 传入；多行内容建议用 shell 变量或临时文件。

### `tickets`

```bash
peng --dir docs/pipeline tickets plan --file tickets.json
peng --dir docs/pipeline tickets --file tickets.json
peng --dir docs/pipeline tickets plan --file tickets.json --serial
```

`tickets.json` 格式：

```json
{
  "T-01": {"deps": [], "estimate": 20},
  "T-02": {"deps": ["T-01"], "estimate": 10},
  "T-03": {"deps": ["T-01"], "estimate": 15},
  "T-04": {"deps": ["T-02", "T-03"], "estimate": 5}
}
```

也支持简化数组：`{"T-01": [], "T-02": ["T-01"]}`。`estimate` 单位为分钟，默认 10。

输出：

- `levels`：拓扑层，同层可并行；
- `critical_path` / `critical_path_minutes`：关键路径；
- `serial_minutes` / `ideal_parallel_minutes` / `speedup`：串行与理想并行估算；
- `problems`：悬空依赖、环；
- `--serial`：按串行估算，`speedup=1.0`，但 `levels` 仍给出可并行分组，便于人工分批。

依赖图有环或悬空依赖时，`tickets` 会在拓扑排序阶段报 `[GRAPH_ERROR]` 并退出 2，不能只靠 `problems` 字段判断。

## 4. 退出码与错误码

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | `validate` 报告不通过；或未捕获的运行时错误 |
| 2 | 业务拒绝（`StateError` / `GraphError` / 文件不存在），或 argparse 参数错误 |

常见 stderr 前缀：

| 错误码 | 含义 | 处置 |
|---|---|---|
| `ALREADY_INIT` | 已初始化 | 加 `--force`，或移走整个流水线目录 |
| `GATE_BLOCKED` | 前进时闸门未过 | 先 `gate approve` |
| `GATE_ALREADY_APPROVED` | 重复确认 | 直接 `transition` |
| `GATE_NO_APPROVER` | 缺 `--by` | 补确认人 |
| `GATE_NO_EVIDENCE` | 缺证据 | 补 `--evidence` |
| `ILLEGAL_TRANSITION` | 不是合法边 | 查 `status.legal_targets` |
| `BACKFLOW_EDGE_LIMIT` | 单边回流超限 | 写 `backflow-report.md` 并停下 |
| `BACKFLOW_GLOBAL_LIMIT` | 全局回流超限 | 同上 |
| `DRAFT_GATE_BLOCKED` | 草案目标闸门未过 | 先过闸门 |
| `DRAFT_NOT_FOUND` | 草案不存在 | 先 `draft create` |
| `BAD_AC_ID` | AC ID 格式不对 | 用 `US1-AC1` 形式 |
| `ARTIFACT_MISSING` | 产物文件不存在 | 先写文件 |
| `BAD_DRAFT_TARGET` | 草案目标不在流水线目录 | 改成相对流水线目录的路径 |
| `GRAPH_ERROR` | ticket 图有环/悬空依赖 | 修 `tickets.json` |
| `NOT_FOUND` | `state.json` 不存在 | 先 `init`，或检查 `--dir` |

## 5. 当前没有 CLI 的配置

以下字段目前只能通过 Python 库或维护脚本写 `state.json`，CLI 没有对应命令：

- `state.env.commands`（L2 的 build/test/health）；
- `Artifact.covers`（产物的 AC 覆盖声明；`ac.derived` 已能满足大部分失效计算）；
- `AC.status`（pending/covered/verified）。

写完必须 `state.save()`，并追加一条审计；示例见 [USAGE.md](../USAGE.md#8-l2l3-环境命令配置)。
