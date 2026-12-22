# CHANGELOG — dev-pipeline-eng

## 1.0.1 (2026-12-22)

### 文档

- 重写 `README.md`：定位、快速开始、阶段/闸门表、模块图、文档索引与边界。
- 新增 `docs/CLI.md`：全部子命令、全局参数、输出字段、退出码与错误码。
- 新增 `docs/DEVELOPMENT.md`：模块依赖、状态模型、失效图、校验器扩展、测试与发布清单。
- 重写 `USAGE.md`：从 init 到 done 的完整走查，补 L2/L3 配置、草案、失效、备份恢复与排障。
- 更新 `AGENT.md`：可照抄的 agent 主循环、阶段/闸门表、next 首目标限制与错误处置。
- 文档明确“9 个状态节点”与“8 个逻辑阶段”的口径。

### 修复

- `draft promote` 在目标产物尚未登记时抛出 `KeyError`；现在会创建 Artifact 记录，CLI promote 自动 `stamp` 并返回 hash。
- `init --force` 先加载已有审计链再追加，避免 `seq=1/prev_hash` 断裂。
- L1 `artifact-hash` 把空哈希视为“未登记/失效”，与 `invalidate` 清空哈希的行为一致。
- `tickets plan --serial` 现在按串行估算（`speedup=1.0`），不再被忽略。

### 测试

- 47 checks（`test_smoke.py` 24 + `test_validators.py` 23），覆盖新增的 init --force、空哈希、draft promote、serial 调度回归。

## 1.0.0 (2026-12-21)

首个工程版，与轻量版 `~/.agents/skills/dev-pipeline/` 并存、互不修改。

### 新增

- **显式状态机**（`state_machine.py`）：9 个状态节点（`4` 拆为 `4a/4b`）转移表、闸门前置条件、三档回流计数（普通边 ≤3/全局 ≤6、设计回边 `4a->3` 单独 ≤3）
- **AC 级依赖图**（`graph.py`）：`US1-AC1` 稳定 ID + derived 指针，细粒度失效替代全链广播；覆盖度报告
- **三层校验**（`validate.py`）：L1 结构（state schema / 哈希重算 / AC 引用完整性 / 闸门证据）、L2 行为（build/test/health）、L3 视觉（黄金截图 / 响应式断点）
- **哈希链审计**（`audit.py`）：append-only，改历史必被 `audit verify` 检出
- **草案机制**（`drafts.py`）：闸门等待期预生成可撤销草案，不入哈希、不推进状态
- **Ticket DAG 调度**（`scheduler.py`）：拓扑分层、关键路径、加速比、环检测
- **CLI**（`cli.py`）：init/status/render/ac/gate/transition/stamp/validate/invalidate/audit/draft/tickets
- **JSON Schema**（`schemas/state.schema.json`）
- **自测** 39 条（`tests/test_smoke.py` 21 + `tests/test_validators.py` 18）

### 设计取舍

- 零外部依赖（标准库），Python 3.9+ 兼容
- L3 用文件摘要近似比对（要像素级可接 Pillow，见 README 扩展点）
- 不回改轻量版：两版是不同档位的工具
