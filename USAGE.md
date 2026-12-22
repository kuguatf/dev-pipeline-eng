# 如何用工程版开发一个功能 — 完整走查

> 入口：`~/Documents/Dev/dev-pipeline-eng/pipeline.py`
> 先设别名，后面用 `peng`：
>
> ```bash
> alias peng='python3 "$HOME/Documents/Dev/dev-pipeline-eng/pipeline.py"'
> peng --help   # 应输出 CLI 帮助
> ```
>
> 参数细节见 [docs/CLI.md](docs/CLI.md)；给 agent 的调用契约见 [AGENT.md](AGENT.md)。

## 0. 心智模型

工程版和轻量版的区别：**轻量版靠 prompt 记住流程，工程版靠 `state.json` + 显式状态机**。

- 阶段、闸门、回流、AC 都写到 `docs/pipeline/state.json`；
- 每次变更走 CLI，不靠“我记得上一步说过什么”；
- 旁边还有 `audit.jsonl`（哈希链）和 `drafts/`（闸门期草案）；
- 产物文件仍在 `docs/pipeline/`，`stamp` 把文件内容与 state 里的哈希绑定。

一条铁律：**只通过 CLI 改状态**。唯一例外是 `env.commands` 这类当前 CLI 没有入口的字段，见第 8 节。

## 1. 初始化

```bash
cd <项目根>
peng --dir docs/pipeline --project-root . init
peng --dir docs/pipeline render
```

`init` 会创建：

```text
docs/pipeline/
├── state.json
├── audit.jsonl
└── drafts/        # 第一次 create 草案时才出现
```

如果 `state.json` 已存在：`[ALREADY_INIT]`。`--force` 会重建 state 并保留审计链，但不会删产物；要彻底重来，先移走整个目录（见第 12 节）。

## 2. 阶段 1 — 需求拆解

```bash
cat > docs/pipeline/00-requirements.md <<'EOF'
# 需求

## 验收标准
- 用户可以创建一条待办。
- 创建后列表立即显示。
EOF

peng --dir docs/pipeline ac add \
  --id US1-AC1 --text "用户可以创建一条待办" \
  --derived 02-architecture.md#5 04-tests.md#覆盖映射

peng --dir docs/pipeline ac add \
  --id US1-AC2 --text "创建后列表立即显示" \
  --derived 02-architecture.md#6

peng --dir docs/pipeline stamp 00-requirements.md
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline next
```

此时 `next` 返回：

```json
{"stage":"1","blocked":true,"action":"await_gate","gate":1,"message":"闸门 1 未通过：..."}
```

把 `00-requirements.md`、AC 列表、L1 结果给用户看，等明确确认后再过闸门：

```bash
peng --dir docs/pipeline gate approve --gate 1 --by alice \
  --evidence 00-requirements.md --scope "闸门1当次确认"
peng --dir docs/pipeline transition --to 2
```

> `--scope` 是授权范围，只覆盖当次；不要写“永久同意”。L1 的 gate-evidence 校验要求非空 scope。

## 3. 阶段 2 — 技术选型

写 `01-selection.md`（必要时加 `adr/`），然后：

```bash
peng --dir docs/pipeline stamp 01-selection.md
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline next          # await_gate 2
peng --dir docs/pipeline gate approve --gate 2 --by alice \
  --evidence 01-selection.md --scope "闸门2当次确认"
peng --dir docs/pipeline transition --to 3
```

阶段 2 也允许 `2 -> 1` 回流；选型被推翻时直接回需求，不必先过闸门 2（回流不受闸门阻塞）。

## 4. 阶段 3 — 架构/接口/界面

写 `02-architecture.md`、`02-ui/` 等：

```bash
peng --dir docs/pipeline stamp 02-architecture.md
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline next          # await_gate 3
peng --dir docs/pipeline gate approve --gate 3 --by alice \
  --evidence 02-architecture.md --scope "闸门3当次确认"
peng --dir docs/pipeline transition --to 4a
```

阶段 3 的 `next` 在闸门未过时只会让你等闸门；不要在用户未确认时 `transition`。

## 5. 阶段 4a — 界面骨架

目标是“可跑、可看、可截图”，不是完成全部功能：

```bash
# 实现骨架；把截图放到 docs/pipeline/shots/
peng --dir docs/pipeline stamp 02-architecture.md
peng --dir docs/pipeline validate --level L1
# 如果已配置命令，可加 L2：
peng --dir docs/pipeline validate --level L2
peng --dir docs/pipeline next          # await_gate 4
peng --dir docs/pipeline gate approve --gate 4 --by alice \
  --evidence docs/pipeline/shots/ --scope "闸门4当次确认"
peng --dir docs/pipeline transition --to 4b
```

阶段 4a 允许 `4a -> 3` 的设计回边：单独计数 ≤3，不计全局，也不重置闸门；适合“骨架暴露了设计问题”的轻量回退。

## 6. 阶段 4b — 编码接线

先做 ticket DAG，再按层实现：

```bash
cat > tickets.json <<'EOF'
{
  "T-01": {"deps": [], "estimate": 20},
  "T-02": {"deps": ["T-01"], "estimate": 10},
  "T-03": {"deps": ["T-01"], "estimate": 15},
  "T-04": {"deps": ["T-02", "T-03"], "estimate": 5}
}
EOF

peng --dir docs/pipeline tickets plan --file tickets.json
```

输出 `levels`（同层可并行）、`critical_path`、`speedup`、`problems`。没有子代理时按 level 分批串行；不要把所有 ticket 都串成一条链。

编码完成后：

```bash
peng --dir docs/pipeline validate --level L2
peng --dir docs/pipeline next          # transition 5
peng --dir docs/pipeline transition --to 5
```

阶段 4b 有自环 `4b -> 4b`：测试失败/返工时可以留在 4b 重做；它按普通回流计数（每边 ≤3、全局 ≤6）。

## 7. 阶段 5~8 — 测试、评审、运维、文档

### 阶段 5 — 测试生成

写测试和 `04-tests.md`，把 AC 到测试的映射写清楚，然后：

```bash
peng --dir docs/pipeline validate --level L2
peng --dir docs/pipeline transition --to 6
```

阶段 5 允许 `5 -> 4b` 回流：测试失败就回实现，不要硬推评审。

### 阶段 6 — 三轴评审

写 `05-review.md`（功能/质量/风险三轴），然后：

```bash
peng --dir docs/pipeline validate --level L1
peng --dir docs/pipeline next          # await_gate 5
peng --dir docs/pipeline gate approve --gate 5 --by alice \
  --evidence 05-review.md --scope "闸门5当次确认"
peng --dir docs/pipeline transition --to 7
```

阶段 6 同时允许 `6 -> 3`（设计回流）和 `6 -> 4b`（实现回流）。`next` 只给第一个合法目标 `7`；要回流请显式：

```bash
peng --dir docs/pipeline transition --to 3
# 或
peng --dir docs/pipeline transition --to 4b
```

### 阶段 7 — 运维排障

写 `06-ops/`（启动、日志、监控、回滚），然后：

```bash
peng --dir docs/pipeline transition --to 8
```

阶段 7 允许 `7 -> 3`：运维发现设计缺陷时回设计。

### 阶段 8 — 文档同步

更新 README/使用文档/变更记录，最后：

```bash
peng --dir docs/pipeline transition --to done
peng --dir docs/pipeline render
```

## 8. L2/L3 环境命令配置

L2 读取 `state.env.commands`，但当前版本**没有 `env set` CLI**。这是一次性维护配置，建议用库调用写入，并追加审计：

```bash
PYTHONPATH="$HOME/Documents/Dev/dev-pipeline-eng/src" python3 - <<'PY'
from pathlib import Path
from pipeline_eng.core import Pipeline

p = Pipeline(Path("docs/pipeline"), Path("."))
cmds = {
    "build": "npm run build",
    "test": "npm test",
    "health": "curl --max-time 5 -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3000/",
}
p.state.env["commands"] = cmds
p.state.save(p.state_path)
p.audit.append("env_configured", {"commands": cmds})
print("env.commands written")
PY

peng --dir docs/pipeline validate --level L2
```

约束：

- `build` / `test` 在 `project_root` 下执行，超时 180s；
- `health` 必须含 `--max-time` 或 `-m `，超时 30s；stdout 为空或 2xx/3xx 才算通过；
- 未声明命令即 L2 失败，不会静默跳过；
- 不要把密钥写进 `state.json`；命令从环境变量读取密钥。

L3：

```bash
peng --dir docs/pipeline validate --level L3 --golden golden/
```

- `pipeline_dir/shots/**/*.png` 和 `--golden` 下同名文件做 sha256 精确比对；
- 没传 `--golden`、无截图、缺基线都算失败；
- `viewport-breakpoints` 扫描项目 CSS，要求 1280px / 375px 断点。

## 9. 闸门等待期用草案

等用户回闸门时，可以预生成下游产物；草案可撤销，不推进状态：

```bash
peng --dir docs/pipeline draft create --name arch-draft \
  --content "# 架构设计…" --target 02-architecture.md
peng --dir docs/pipeline draft list

# 闸门未过时 promote 会被拒：DRAFT_GATE_BLOCKED
peng --dir docs/pipeline draft promote --name arch-draft --gate 2

# 闸门通过后 promote；CLI 会自动 stamp 并写回哈希
peng --dir docs/pipeline gate approve --gate 2 --by alice \
  --evidence 01-selection.md --scope "闸门2当次确认"
peng --dir docs/pipeline draft promote --name arch-draft --gate 2

# 确认无误后清理草案
peng --dir docs/pipeline draft discard --name arch-draft
```

`promote` 会覆盖同名目标；目标必须在 `docs/pipeline/` 内。草案头部和 `DRAFT-META` 会在 promote 时去掉。

## 10. 改需求时用 AC 级失效

```bash
peng --dir docs/pipeline invalidate --ac US1-AC1
```

输出 `affected` 是引用了该 AC 的产物路径。已登记产物的 hash 会被清空，下一次 L1 会报“未登记哈希或哈希失效”；重新 `stamp` 后再校验。

不要因为改一条 AC 就把 00~08 全部重做；`derived` 指针和 `covers` 就是为了避免这种全链广播。

## 11. 看状态、审计与恢复

```bash
peng --dir docs/pipeline render          # 人可读
peng --dir docs/pipeline status          # 机器可读
peng --dir docs/pipeline next            # 下一步
peng --dir docs/pipeline audit verify    # 整条链
peng --dir docs/pipeline audit tail --n 5
```

`audit verify` 返回 `ok:false` 时不要继续写；先恢复备份，再排查是谁改了历史。

备份/恢复（state、审计、产物、草案都在同一目录）：

```bash
# 备份
cp -a docs/pipeline "docs/pipeline.bak-$(date +%Y%m%d-%H%M%S)"

# 恢复（确认没有进程在写）
rm -rf docs/pipeline
mv docs/pipeline.bak-20261222-120000 docs/pipeline
peng --dir docs/pipeline audit verify
```

要彻底重建（包括审计）：

```bash
mv docs/pipeline docs/pipeline.old-$(date +%Y%m%d-%H%M%S)
peng --dir docs/pipeline --project-root . init
```

只重建 state 用 `init --force`；它会保留审计链，不会清空旧审计。

## 12. 常见错误与处理

| 退出 | 错误码 | 含义 | 处置 |
|---|---|---|---|
| 2 | `NOT_FOUND` | `state.json` 不存在 | 先 `init`，或检查 `--dir` 是否相对当前目录 |
| 2 | `GATE_BLOCKED` | 前进时闸门未过 | 先 `gate approve`，再 `transition` |
| 2 | `ILLEGAL_TRANSITION` | 不是合法边 | 看 `status.legal_targets` |
| 2 | `BACKFLOW_EDGE_LIMIT` / `BACKFLOW_GLOBAL_LIMIT` | 回流超限 | 写 `backflow-report.md`，停下让用户决定 |
| 2 | `DRAFT_GATE_BLOCKED` | 草案目标闸门未过 | 先过闸门 |
| 2 | `DRAFT_NOT_FOUND` | 草案不存在 | 先 `draft create` |
| 2 | `ARTIFACT_MISSING` | 产物不存在 | 先写文件再 `stamp` |
| 2 | `ALREADY_INIT` | 已初始化 | `--force` 或移走整个目录 |
| 2 | `GRAPH_ERROR` | ticket 图有环/悬空依赖 | 修 `tickets.json` |
| 1 | `validate` 不通过 | L1/L2/L3 有失败项 | 看 JSON 的 `results`，按 `detail/evidence` 修 |
| 1 | 空哈希 | 产物已登记但没 stamp | `stamp` 后重跑 L1 |

L1 常见失败：

- `artifact-hash`：文件不存在、空哈希、哈希不一致 → 写文件/`stamp`；
- `ac-uniqueness`：`covers` 未知 AC、`derived` 空或重复 → 修 AC 或产物声明；
- `gate-evidence`：闸门缺 `by/evidence/scope` → 重新 `gate approve`（已 approved 的不能重复，需修 state 或重建闸门流程）。

## 13. 与轻量版的分工

- 轻量版：没有 CLI 约束也能跑，适合“任何 agent 都能接手”；
- 工程版：状态强一致优先，适合细粒度失效、并行调度、防篡改审计；
- 两版文件互不引用，可以同时装。工程版 `state.json` 可用 `render` 导出可读状态卡。
