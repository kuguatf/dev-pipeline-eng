# Agent 如何调用工程版开发新应用

> 面向：AI agent（Claude Code / Codex / DSH subagent 等）
> 入口：`~/Documents/Dev/dev-pipeline-eng/pipeline.py`（下文 `peng` 等价于 `python3 <该路径>`）
> 人类使用说明：[USAGE.md](USAGE.md)；命令细节：[docs/CLI.md](docs/CLI.md)

## 0. 一句话

Agent 的循环是：**读 `next` → 执行它说的 → 再读 `next`**。全部通过子进程调用 CLI。

**不要**自己读/写 `state.json`，**不要**直接改 `audit.jsonl`，**不要**用 `--force` 越过闸门。

## 1. 调用约定

```bash
python3 ~/Documents/Dev/dev-pipeline-eng/pipeline.py --dir <项目>/docs/pipeline <子命令>
```

| 约定 | 说明 |
|---|---|
| 全局参数位置 | `--dir` / `--project-root` / `--json` 必须写在**子命令之前** |
| 返回格式 | 默认 JSON；解析 stdout |
| 退出码 | 0=成功，2=业务拒绝（stderr 有 `[CODE]`），1=校验失败或未捕获错误 |
| 失败信号 | 读 stderr 的 `[CODE]`，不要看文案猜测 |
| 状态文件 | **只通过 CLI 改**；`state.json` / `audit.jsonl` 不是 agent 的编辑对象 |
| 工作目录 | `--project-root` 是 L2/L3 命令的 cwd；`--dir` 是流水线目录 |

## 2. agent 主循环（可照抄）

```python
import json
import subprocess
import sys

CLI = "/Users/fang/Documents/Dev/dev-pipeline-eng/pipeline.py"
PY = sys.executable
PD = "<项目>/docs/pipeline"

def peng(*args):
    r = subprocess.run(
        [PY, CLI, "--dir", PD, *args],
        capture_output=True, text=True,
    )
    return r.returncode, r.stdout, r.stderr

# === 步骤 0：初始化（仅一次） ===
rc, out, err = peng("init", "--project-root", "<项目根>")
if rc != 0 and "ALREADY_INIT" not in err:
    raise SystemExit(f"init failed: {err}")

# === agent 的无限循环 ===
while True:
    rc, out, err = peng("next")
    if rc != 0:
        raise SystemExit(f"next failed: {err}")
    n = json.loads(out)

    if n["action"] == "await_gate":
        # 停下来，把证据展示给用户，等明确答复
        # 用户同意后：
        rc, _, err = peng(
            "gate", "approve",
            "--gate", str(n["gate"]),
            "--by", "<用户>",
            "--evidence", "<证据路径>",
            "--scope", f"闸门{n['gate']}当次",
        )
        if rc != 0:
            raise SystemExit(f"gate approve failed: {err}")
        continue

    if n["action"] == "transition":
        # 先校验，再推进；不要跳过 validate
        rc, _, err = peng("validate", "--level", "L1")
        if rc != 0:
            # 看 stdout 的 results，修复后重试；不要直接 transition
            raise SystemExit("validate failed; fix artifacts first")

        rc, _, err = peng("transition", "--to", str(n["to"]))
        if rc != 0:
            raise SystemExit(f"transition rejected: {err}")
        continue

    if n["action"] == "done":
        break
```

要点：

- `next` 的 `transition` 只给**第一个**合法目标。阶段 6 有 `7/3/4b` 三个目标，默认给 `7`；需要回流时自己读 `status.legal_targets` 并显式 `transition --to 3` 或 `4b`。
- `next` 可能附带 `stale_artifacts`；先处理失效产物（`stamp` / 重写），再推进。
- 每次写完产物都要 `stamp <path>`，否则 L1 的 `artifact-hash` 会失败。
- `validate` 失败时退出 1，不要把它当成“可忽略警告”。

## 3. 每个阶段 agent 要做什么

| 阶段 | agent 动作 | 关键 CLI / 产物 |
|---|---|---|
| `1` 需求 | 写 `00-requirements.md`，登记 AC | `ac add --id US1-AC1 --text ... --derived ...` |
| `2` 选型 | 写 `01-selection.md` + ADR | `stamp` / `validate --level L1` |
| `3` 架构/界面 | 写 `02-architecture.md` / `02-ui/` | `stamp` / `validate` |
| `4a` 骨架 | 可跑骨架 + 截图 | `stamp` + `validate --level L2`（若已配置命令） |
| `4b` 编码 | 按 tickets 实现 | `tickets plan --file tickets.json` |
| `5` 测试 | 测试 + `04-tests.md` | `validate --level L2` |
| `6` 评审 | `05-review.md` 三轴 | `validate --level L1`，过闸门 5 |
| `7` 运维 | `06-ops/` | — |
| `8` 文档 | 更新文档 | `transition --to done` |

**每一步都要：`stamp <产物>` → `validate --level L1` → 再 `next`。**

阶段与闸门：

| 离开阶段 | 闸门 | 条件 |
|---|---|---|
| `1` | 1 | 需求/AC 证据，用户确认 |
| `2` | 2 | 选型/ADR 证据，用户确认 |
| `3` | 3 | 架构/界面证据，用户确认 |
| `4a` | 4 | 可运行骨架 + 截图，用户确认 |
| `6` | 5 | 评审证据，用户确认 |

`4b -> 5`、`5 -> 6`、`7 -> 8`、`8 -> done` 没有闸门。

## 4. 拿到闸门时的行为

`next` 返回 `action: "await_gate"` 时，**agent 必须停**：

1. 把证据展示给用户（截图路径、文档摘要、`validate` 输出）；
2. 等用户明确答复；
3. 用户同意后：

```bash
peng gate approve --gate 1 --by "<用户>" \
  --evidence 00-requirements.md --scope "闸门1当次"
```

4. `--scope` 只覆盖当次，不要写“永久同意”。

**禁止**：用户没答复就 `transition`；用 `--force` 绕过闸门（那是测试用的）。

## 5. 出错时怎么处理

| stderr `[CODE]` | agent 该做什么 |
|---|---|
| `GATE_BLOCKED` | 回到 `await_gate` 流程：先展示证据，等用户 |
| `ILLEGAL_TRANSITION` | 读 `status.legal_targets`，选合法目标 |
| `BACKFLOW_EDGE_LIMIT` / `BACKFLOW_GLOBAL_LIMIT` | 写 `backflow-report.md`，停下让用户决定 |
| `DRAFT_GATE_BLOCKED` | 闸门未过，先过闸门再 promote |
| `DRAFT_NOT_FOUND` | 先 `draft create` |
| `ARTIFACT_MISSING` | 先写产物文件，再 `stamp` |
| `BAD_AC_ID` | 用 `US1-AC1` 形式 |
| `GRAPH_ERROR` | 修 `tickets.json` 的环/悬空依赖 |
| `NOT_FOUND` | 检查 `--dir` 是否指到了 `state.json` 所在目录 |

`validate` 退出 1 时看 stdout 里的 `results`：

- `artifact-hash` 失败：文件缺失 / 空哈希 / 内容变了 → 写文件或 `stamp`；
- `gate-evidence` 失败：闸门缺 `by/evidence/scope` → 补证据，不要绕过；
- `viewport-breakpoints` 失败：补 `1280px` / `375px` 的 `@media`；
- L2 缺命令：配置 `state.env.commands`（见 USAGE 第 8 节）。

## 6. 三个工程版特有工具

### 6.1 等待闸门时预生成草案

```bash
peng draft create --name arch-draft \
  --content "# 架构草稿…" --target 02-architecture.md
peng draft list

# 闸门未过时会被拒（DRAFT_GATE_BLOCKED）
peng draft promote --name arch-draft --gate 2

# 用户过闸门后：
peng gate approve --gate 2 --by "<用户>" \
  --evidence 01-selection.md --scope "闸门2当次"
peng draft promote --name arch-draft --gate 2
```

- 草案不进哈希、不推进状态；
- CLI 的 `promote` 会自动 `stamp` 目标；草案文件仍保留，确认后 `draft discard --name ...`；
- `promote` 会覆盖同名目标，目标必须在 `docs/pipeline/` 内。

### 6.2 改需求时只失效相关产物

```bash
peng invalidate --ac US1-AC1
```

输出 `affected: [...]`；只失效引用了该 AC 的产物，不波及其他。失效后重新 `stamp` 再 `validate`。

### 6.3 ticket DAG 调度

```bash
peng tickets plan --file tickets.json
# 或串行估算
peng tickets plan --file tickets.json --serial
```

输出 `levels`（同层可并行）/ `critical_path` / `speedup` / `problems`。若运行时不支持子代理，按 level 分批串行，而不是全串行。

## 7. 一个最小可跑示例（agent 视角）

```text
$ peng init --project-root .
$ peng ac add --id US1-AC1 --text "用户可创建待办" --derived 02-architecture.md#5
$ peng stamp 00-requirements.md
$ peng validate --level L1            # ok=true
$ peng next                          # {"action":"await_gate","gate":1,...}
  → 展示 00-requirements.md 给用户 → 用户说"通过"
$ peng gate approve --gate 1 --by alice --evidence 00-requirements.md --scope "闸门1当次"
$ peng next                          # {"action":"transition","to":"2",...}
$ peng transition --to 2
$ peng next                          # {"action":"await_gate","gate":2,...}
  ...
```

## 8. 给 agent 的硬规则

1. **只通过 CLI 改状态**，不直接编辑 `state.json` / `audit.jsonl`。
2. **闸门必停**：拿到 `await_gate` 就把控制权交回用户，不能自己替用户点头。
3. **校验先行**：过闸门前必须 `validate --level L1`；行为层 L2 视阶段开。
4. **不用 `--force`**：会绕过闸门与回流上限。
5. **产物哈希同步**：写完文件就 `stamp <path>`。
6. **共享 `state.json` 非并发热点**：多 agent 并行时，每个 ticket 写自己文件，状态由主 agent 统一改。
7. **不把密钥写进 state**：L2 命令从环境变量读密钥。
