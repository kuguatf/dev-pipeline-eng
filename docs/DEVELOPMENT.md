# 开发指南

> 面向修改 `dev-pipeline-eng` 本身的开发者。只使用这个工具跑项目流程，请看 [USAGE.md](../USAGE.md)；CLI 参数请看 [CLI.md](CLI.md)。

## 1. 技术栈与约束

- Python **3.9+**，只使用标准库，无 `requirements.txt` / `pyproject.toml`。
- 入口 `pipeline.py` 把 `src/` 插入 `sys.path`，所以从任意目录都能直接执行。
- 状态是单一 JSON 文件，写入必须是**原子替换**：先写 `.tmp`，再 `Path.replace()`。
- 每次状态写操作都应同时追加审计事件；哈希链不能断。
- 这是控制面，不负责执行 agent、生成代码、启动服务、操作浏览器；这些由调用方完成。

## 2. 目录结构

```text
dev-pipeline-eng/
├── pipeline.py                 # 直接运行入口
├── src/pipeline_eng/
│   ├── cli.py                  # argparse + 命令处理
│   ├── core.py                 # Pipeline 门面：load → 操作 → save → audit
│   ├── model.py                # 状态、阶段、闸门、产物、转移表
│   ├── state_machine.py        # 非法转移、闸门、回流计数
│   ├── graph.py                # AC → 产物失效图、覆盖率
│   ├── validate.py             # L1/L2/L3 校验器与 REGISTRY
│   ├── audit.py                # 哈希链审计
│   ├── drafts.py               # 闸门等待期草案
│   └── scheduler.py            # ticket DAG 拓扑分层/关键路径
├── schemas/state.schema.json   # state.json 的 JSON Schema
├── tests/                      # 零依赖自测
├── docs/CLI.md                 # CLI 参考
├── docs/DEVELOPMENT.md         # 本文件
├── README.md                   # 项目入口
├── USAGE.md                    # 端到端使用走查
├── AGENT.md                    # agent 调用契约
└── CHANGELOG.md
```

依赖方向：

```text
cli.py
  └── core.py
        ├── model.py
        ├── state_machine.py
        ├── graph.py
        ├── validate.py
        ├── audit.py
        ├── drafts.py
        └── scheduler.py
```

`model.py` 不反向依赖任何模块；`state_machine.py` / `graph.py` / `validate.py` 只读 `PipelineState`，不直接碰磁盘。磁盘写入集中在 `core.py`、`drafts.py`、`scheduler.py`（只读 tickets 文件）。

## 3. 一次写操作的完整链路

```text
Pipeline.state (lazy load)
  → 业务方法（add_ac / stamp / approve_gate / transition / invalidate / validate）
  → state.save(state_path)          # 原子写
  → audit.append(event, payload)    # 哈希链追加
  → CLI 输出 JSON
```

关键点：

- `Pipeline` 是 CLI 与库调用的唯一门面；不要绕过它直接改 `state.json`。
- `AuditLog` 在首次访问时 `load()`，之后 append 到内存和文件。
- `Pipeline.init` 在 `--force` 时也先 `load()` 已有审计，避免把 `seq=1` 追加到旧链尾部。
- `state.save` 会刷新 `updated_at`，但不会自动 `stamp` 产物；文件内容变了必须显式 `stamp`。
- `stamp` 只登记 `state.artifacts[path]`，不会自动发现目录里的新文件。

## 4. 状态模型

`PipelineState` 字段见 `src/pipeline_eng/model.py`：

| 字段 | 作用 |
|---|---|
| `version` | 状态版本，当前 `1.0.0` |
| `project_root` | L2/L3 执行目录 |
| `pipeline_dir` | 流水线目录 |
| `stage` | `1,2,3,4a,4b,5,6,7,8,done` |
| `stage_status` | `in_progress / blocked_on_gate / done` |
| `gates` | 1~5 号闸门：`pending/approved/waived/timed_out` |
| `artifacts` | 产物路径 → `{hash, stage, covers, updated_at}` |
| `acs` | AC ID → `{text, source, derived, status}` |
| `backflow` | 普通边计数、全局总数、设计回边计数 |
| `env` | 预留配置；L2 读取 `env.commands` |
| `created_at/updated_at` | 时间戳 |

阶段与闸门：

| 阶段 | 名称 | 离开该阶段前的闸门 |
|---|---|---|
| `1` | 需求拆解 | 闸门 1 |
| `2` | 技术选型 | 闸门 2 |
| `3` | 架构/接口/界面 | 闸门 3 |
| `4a` | 界面骨架 | 闸门 4 |
| `4b` | 编码接线 | 无 |
| `5` | 测试生成 | 无 |
| `6` | 三轴评审 | 闸门 5 |
| `7` | 运维排障 | 无 |
| `8` | 文档同步 | 无（`8 -> done`） |

注意：README/CHANGELOG 里说“9 阶段”，指 8 个逻辑阶段把 4 拆成 `4a/4b` 后的 9 个状态节点（`1,2,3,4a,4b,5,6,7,8`），再加 `done` 终态；不是 9 个业务阶段。

### 转移表

```text
1  -> 2
2  -> 3 | 1
3  -> 4a | 2
4a -> 4b | 3
4b -> 5 | 4b
5  -> 6 | 4b
6  -> 7 | 3 | 4b
7  -> 8 | 3
8  -> done
done -> (终态)
```

回流判定按 `STAGES.index(to) <= STAGES.index(frm)`：

- 普通回流：`2->1`、`3->2`、`5->4b`、`6->3`、`6->4b`、`7->3`；
- 自环：`4b->4b`，按普通边计数；
- 设计回边：`4a->3`，单独上限 3，不计全局；
- 跨闸门回流会重置目标阶段及其后的已批准闸门；`4a->3` 不重置。

## 5. AC 级失效图

`DependencyGraph` 做两件事：

1. `ac.derived`：AC 指向产物路径（支持 `path#section`，只取 `#` 前路径）；
2. `artifacts.covers`：产物反向声明覆盖的 AC。

失效计算取两者并集，跳过 `00-*`（需求是变化源）。`invalidate` 会把已登记产物的 `hash` 清空，并写一条 `artifacts_invalidated` 审计。

覆盖率与图检查：

- `ac_coverage()`：有引用即 covered；没有任何引用的 AC 进 `orphan_acs`。
- `validate_graph()`：`derived` 指向未登记产物会报问题，但 `02-*` 被豁免（界面/架构目录允许先写后 stamp）；`covers` 引用未知 AC 会报问题。

`Artifact.covers` 目前没有 CLI 命令，库调用时直接设置后 `state.save()` 并追加审计。若只需要失效计算，优先用 `ac add --derived`，不要依赖 `covers`。

## 6. 三层校验

`validate.py` 用 `Validator` Protocol + `REGISTRY` 注册：

```python
class MyValidator:
    level = "L2"
    name = "my-check"
    def check(self, ctx: CheckContext) -> CheckResult:
        ...
```

注册：

```python
REGISTRY["L2"].append(MyValidator())
```

现有校验器：

| 层 | 名称 | 说明 |
|---|---|---|
| L1 | `state-schema` | 阶段/AC ID/闸门状态枚举 |
| L1 | `artifact-hash` | 产物存在、空哈希、哈希不一致 |
| L1 | `ac-uniqueness` | covers 未知 AC、derived 空/重复 |
| L1 | `gate-evidence` | approved/waived 闸门的 by/evidence/scope |
| L2 | `build` / `tests` / `health-check` | 真跑 state.env.commands |
| L3 | `golden-screenshot` | `shots/` 与 golden 的 sha256 精确比对 |
| L3 | `viewport-breakpoints` | CSS 中 1280/375 断点 |

L2 命令执行细节：

- `subprocess.run(shell=True, cwd=project_root, timeout=180)`；
- `health` 必须含 `--max-time` 或 `-m `，超时 30s；
- 健康输出为空或匹配 `^[23]\d\d$` 才算成功；
- 输出截尾 800 字进入 `evidence.tail`。

L3 细节：

- 黄金截图按**文件字节**比对，不做像素/感知哈希；截图编码变化会误报。
- 只扫描 `project_root` 下前 20 个 `.css`，断点必须写成 `1280px` / `375px` 的 `@media`。
- 未传 `--golden` 时 `golden-screenshot` 直接失败，不会跳过。

## 7. 审计链

`AuditLog` 记录：

```json
{"seq":1,"prev_hash":"000...","event":"pipeline_init","payload":{},"ts":"...","hash":"..."}
```

`hash = sha256(json.dumps(base, sort_keys=True, separators=(",",":"), ensure_ascii=False))`。`verify()` 检查 `seq` 连续、`prev_hash` 匹配、`hash` 重算一致。

改历史、删行、改 `seq` 都会破坏链。`init --force` 会保留并续接旧链；要清空审计只能整目录重建。

## 8. 草案、调度与并发

- `DraftManager.promote` 只负责去掉 DRAFT 头并写目标文件；CLI 的 `draft promote` 随后调用 `Pipeline.stamp`，所以 state 里一定有哈希。
- 草案不进入 `state.artifacts`，不参与 L1；`promote` 前必须闸门 approved。
- `TicketGraph.plan` 用 Kahn 分层；`--serial` 只影响耗时估算，`levels` 仍可用于分批。
- 当前没有文件锁。多个 agent 同时写同一个 `state.json` 会 last-write-wins；并行时只让主 agent 写状态，ticket 各自写自己的文件。

## 9. 扩展指南

### 新增 CLI 子命令

1. 在 `build_parser()` 注册子命令和参数；
2. 在 `cmd_*` handler 里只调用 `Pipeline` 方法；
3. 写操作必须走 `Pipeline` 的 save + audit；
4. 业务拒绝用 `StateError(code, message)`，CLI 会自动转 `[CODE]` + 退出 2；
5. 在 `tests/test_validators.py` 加端到端用例。

### 新增状态或闸门

同步修改：

- `model.py` 的 `STAGES`、`STAGE_NAMES`、`GATE_AFTER`、`TRANSITIONS`；
- `schemas/state.schema.json` 的 `stage` / gate `maximum`；
- `validate.py` 的 `STAGES_ALL`；
- 本文档和 README 的阶段表；
- `tests/test_smoke.py` 的转换/回流断言。

改转移表时先确认 `done` 终态和 `is_backflow` 的拓扑序没有破坏。

### 新增校验器

实现 `check(ctx) -> CheckResult`，放进 `REGISTRY` 对应层。L2/L3 失败要给出可复现的 `detail` / `evidence`，不要只返回布尔值。

### 新增产物约定

建议文件名：

- `00-requirements.md`：需求与 AC；
- `01-selection.md` + `adr/`：选型与 ADR；
- `02-architecture.md` + `02-ui/`：架构与界面；
- `04-tests.md`：测试与覆盖映射；
- `05-review.md`：三轴评审；
- `06-ops/`：运维排障；
- `shots/`：L3 截图。

写完立即 `stamp`；不要指望 `validate` 自动发现新文件。

## 10. 开发与测试

```bash
cd ~/Documents/Dev/dev-pipeline-eng

# 全量（不依赖 pytest）
bash tests/run_tests.sh

# 分开跑
python3 tests/test_smoke.py        # 状态机/图/审计/草案/调度
python3 tests/test_validators.py   # L1/L2/L3 + CLI 端到端

# 语法检查（可选）
python3 -m compileall -q src pipeline.py
```

当前基线：**47 checks / 0 failures**（24 + 23），Python 3.9+ 标准库。

修改后至少验证：

1. `init` → `gate approve` → `transition` 主流程；
2. 闸门未过前进被拒；
3. `invalidate` 只命中相关产物；
4. `audit verify` 仍为 OK；
5. `draft promote` 能自动 stamp；
6. `tickets plan` 有环时报错；
7. 改 `state.env.commands` 后 L2 能跑；
8. 文档示例命令可复制执行。

## 11. 发布检查清单

- [ ] `bash tests/run_tests.sh` 全绿
- [ ] `python3 -m compileall -q src pipeline.py` 无错误
- [ ] 新增/修改的状态字段已同步 `schemas/state.schema.json`
- [ ] 新增 CLI 已写进 `docs/CLI.md`
- [ ] 使用流程变化已写进 `USAGE.md`
- [ ] agent 契约变化已写进 `AGENT.md`
- [ ] `CHANGELOG.md` 记录行为变化和兼容性影响
- [ ] 没有引入第三方依赖；没有把 `state.json` 变成需要手工编辑的常规入口

## 12. 当前边界与已知限制

- **没有并发锁**：同一流水线只允许一个写者；多 agent 并行时由主 agent 统一下状态。
- **没有自动发现产物**：`stamp` 只处理已知路径；新文件必须显式 stamp。
- **没有 `env` / `covers` / `AC.status` CLI**：这些字段目前用库或维护脚本写，见 USAGE。
- **L3 是字节比对**：截图重新编码、压缩参数变化会误报；需要像素级时接 Pillow（当前刻意不引入依赖）。
- **`next` 只给一个目标**：阶段 6 的回流分支要读 `status.legal_targets`。
- **`init --force` 不清理产物**：只重建 state；要彻底重来请移走整个 `docs/pipeline`。
- **审计没有文件锁/远程存储**：适合本地单机；生产级多写需要外层锁或数据库。
