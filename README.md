# dev-pipeline-eng（工程版）

> 面向 AI agent 的本地开发流水线控制面：**显式状态机 + AC 级依赖追踪 + 三层校验 + 哈希链审计 + 草案机制 + ticket DAG 调度**。
>
> 它不负责写代码、起服务或操作浏览器；它负责把“现在该做什么、能不能推进、证据够不够”变成机器可校验的事实。

## 1. 它解决什么问题

轻量版把状态写在 `state.md`，靠 prompt 判断能否推进；工程版把机制下沉到代码：

| 机制 | 轻量版 | 工程版 |
|---|---|---|
| 状态 | `state.md`（人机共读） | `state.json`（单一事实源） |
| 转换 | prompt 判断 | 显式转移表，非法转移直接拒绝 |
| 闸门 | 文档约定 | 状态机前置条件 + 证据/授权范围 |
| 失效 | 00 哈希一变全链失效 | AC 级 DAG，只失效引用变化 AC 的产物 |
| 校验 | grep 数数 | L1 结构 / L2 行为 / L3 视觉三层插件 |
| 审计 | 追加日志（可手改） | 哈希链，改历史必被检出 |
| 等闸门 | 只允许只读 | 草案：预生成可撤销产物，不推进状态 |
| 并行 | 自然语言依赖图 | ticket DAG 拓扑分层 + 关键路径 |

适合需要**状态强一致、细粒度失效、并行调度、防篡改审计**的项目；不需要这些时，轻量版仍然够用。

## 2. 环境要求

- Python **3.9+**（推荐 3.14），只用标准库，无需 `pip install`。
- 可写本地文件系统；状态默认落在 `<项目根>/docs/pipeline/`。
- 不需要数据库、服务端或网络。

```bash
# 直接执行（已带 shebang + 可执行位）
~/Documents/Dev/dev-pipeline-eng/pipeline.py --help

# 或设别名
alias peng='python3 "$HOME/Documents/Dev/dev-pipeline-eng/pipeline.py"'
peng --help
```

> `--dir` 默认是**相对当前目录**的 `docs/pipeline`。要么先 `cd <项目根>`，要么显式传 `--dir /绝对路径/docs/pipeline`。

## 3. 60 秒快速开始

```bash
cd <项目根>
PENG="$HOME/Documents/Dev/dev-pipeline-eng/pipeline.py"

# 1. 初始化
python3 "$PENG" --dir docs/pipeline --project-root . init

# 2. 写需求文件，登记验收标准
cat > docs/pipeline/00-requirements.md <<'EOF'
# 需求

## 验收标准
- 用户可以创建一条待办。
EOF

python3 "$PENG" --dir docs/pipeline ac add \
  --id US1-AC1 --text "用户可以创建一条待办" \
  --derived 02-architecture.md#5 04-tests.md#覆盖映射

# 3. 盖产物哈希 + L1 结构校验
python3 "$PENG" --dir docs/pipeline stamp 00-requirements.md
python3 "$PENG" --dir docs/pipeline validate --level L1

# 4. 看下一步；闸门 1 未过时 next 会返回 await_gate
python3 "$PENG" --dir docs/pipeline next

# 5. 用户确认后过闸门并推进
python3 "$PENG" --dir docs/pipeline gate approve --gate 1 --by alice \
  --evidence 00-requirements.md --scope "闸门1当次确认"
python3 "$PENG" --dir docs/pipeline transition --to 2

# 6. 人可读状态卡 / 机器状态
python3 "$PENG" --dir docs/pipeline render
python3 "$PENG" --dir docs/pipeline status
```

## 4. 工作模型

### 阶段与闸门

| 阶段 | 名称 | 离开前闸门 | 典型产物 |
|---|---|---|---|
| `1` | 需求拆解 | 闸门 1 | `00-requirements.md`、AC |
| `2` | 技术选型 | 闸门 2 | `01-selection.md`、`adr/` |
| `3` | 架构/接口/界面 | 闸门 3 | `02-architecture.md`、`02-ui/` |
| `4a` | 界面骨架 | 闸门 4 | 可运行骨架、`shots/` |
| `4b` | 编码接线 | 无 | 代码、tickets 实现 |
| `5` | 测试生成 | 无 | 测试、`04-tests.md` |
| `6` | 三轴评审 | 闸门 5 | `05-review.md` |
| `7` | 运维排障 | 无 | `06-ops/` |
| `8` | 文档同步 | 无 | 文档更新 |

> 8 个逻辑阶段把 `4` 拆成 `4a/4b`，共 9 个状态节点，再加 `done` 终态。闸门编号是 1~5，不是每个阶段都有闸门。

### 每次操作的基本纪律

1. 写产物文件；
2. `stamp <path>` 重算哈希；
3. `validate --level L1`（需要行为/视觉时加 L2/L3）；
4. `gate approve`（需要用户确认时）；
5. `transition --to <next>`；
6. 随时 `status` / `next` / `render`。

**闸门必须停**：`next` 返回 `await_gate` 时，把证据给用户看，等明确答复再 `gate approve`；不要自己替用户点头。

## 5. 常用命令

```bash
peng --dir docs/pipeline status
peng --dir docs/pipeline next
peng --dir docs/pipeline render
peng --dir docs/pipeline ac add --id US1-AC1 --text "..." --derived 02-architecture.md#5
peng --dir docs/pipeline stamp 00-requirements.md
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline gate approve --gate 1 --by alice --evidence 00-requirements.md --scope "当次"
peng --dir docs/pipeline transition --to 2
peng --dir docs/pipeline invalidate --ac US1-AC1
peng --dir docs/pipeline audit verify
peng --dir docs/pipeline draft create --name arch --content "# ..." --target 02-architecture.md
peng --dir docs/pipeline draft promote --name arch --gate 2
peng --dir docs/pipeline tickets plan --file tickets.json
```

完整参数、输出和错误码见 **[docs/CLI.md](docs/CLI.md)**。

## 6. 核心模块

| 模块 | 职责 |
|---|---|
| `cli.py` | argparse 子命令、输出、退出码 |
| `core.py` | 门面：加载 → 操作 → 原子保存 → 审计 |
| `model.py` | 状态、阶段、闸门、产物、转移表 |
| `state_machine.py` | 非法转移、闸门、回流计数、闸门重置 |
| `graph.py` | AC → 产物失效图、覆盖率、图健康检查 |
| `validate.py` | L1/L2/L3 校验器与 REGISTRY |
| `audit.py` | 哈希链追加与校验 |
| `drafts.py` | 闸门等待期草案 |
| `scheduler.py` | ticket DAG 拓扑分层、关键路径、加速比 |
| `schemas/state.schema.json` | `state.json` 的 JSON Schema |

更细的数据流、扩展点和测试约定见 **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)**。

## 7. 项目结构

```text
dev-pipeline-eng/
├── pipeline.py
├── src/pipeline_eng/
│   ├── cli.py  core.py  model.py  state_machine.py
│   ├── graph.py  validate.py  audit.py  drafts.py  scheduler.py
├── schemas/state.schema.json
├── tests/
├── docs/CLI.md
├── docs/DEVELOPMENT.md
├── README.md
├── USAGE.md
├── AGENT.md
└── CHANGELOG.md
```

## 8. 开发与测试

```bash
cd ~/Documents/Dev/dev-pipeline-eng
bash tests/run_tests.sh
python3 tests/test_smoke.py
python3 tests/test_validators.py
python3 -m compileall -q src pipeline.py
```

当前基线：**47 checks / 0 failures**（24 + 23），Python 3.9+ 标准库。测试覆盖状态机闸门/回流、AC 失效、设计回边、审计防篡改、草案 promote、DAG 调度与环检测、三层校验器与 CLI 端到端。

## 9. 文档索引

| 文档 | 读者 | 内容 |
|---|---|---|
| [USAGE.md](USAGE.md) | 使用者 / agent 操作者 | 从 init 到 done 的完整走查、配置、恢复 |
| [docs/CLI.md](docs/CLI.md) | 使用者 | 每个命令的参数、输出、退出码 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 开发者 | 模块、数据流、扩展、测试、发布清单 |
| [AGENT.md](AGENT.md) | AI agent | 子进程调用契约、主循环、错误处置 |
| [CHANGELOG.md](CHANGELOG.md) | 维护者 | 版本与行为变化 |

## 10. 设计取舍与边界

- **零外部依赖**：保证拿来就能跑；代价是 L3 用文件字节摘要比对，不是像素比对。
- **状态强一致优先**：非法转移直接拒绝，不提供“软性越过”。
- **本地单写者**：当前没有文件锁；多 agent 并行时只让主 agent 写 `state.json`。
- **不自动发现产物**：`stamp` 只处理显式路径；新文件要自己登记。
- **审计保留**：`init --force` 重建 state 但保留并续接审计链；要清空审计请移走整个流水线目录。

## 11. 与轻量版的关系

轻量版在 `~/.agents/skills/dev-pipeline/`，适合“零基础设施、任何 agent 都能跑”；工程版不修改它，两版可以并存。工程版不是替代品，而是需要状态强一致时的另一档工具。
