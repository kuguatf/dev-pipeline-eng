"""工程版流水线 — 数据模型。

设计原则：
1. 机器可读是默认，人可读是渲染层的事（render.py）；
2. 状态是产物哈希的函数，不独立维护可能不一致的副本；
3. 一切变更走审计日志，可追溯、可验证。

Python 3.9+ 兼容（不依赖 3.10+ 特性）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


NOW_FMT = "%Y-%m-%dT%H:%M:%S%z"


def now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime(NOW_FMT)


# ---------------------------------------------------------------------------
# 阶段与闸门
# ---------------------------------------------------------------------------

# 9 阶段，4 拆 4a/4b。顺序即拓扑序。
STAGES: List[str] = ["1", "2", "3", "4a", "4b", "5", "6", "7", "8"]

# 闸门：阶段 -> 闸门号。前置闸门未过不得进入下一阶段。
GATE_AFTER: Dict[str, int] = {
    "1": 1,
    "2": 2,
    "3": 3,
    "4a": 4,
    "6": 5,
}

STAGE_NAMES: Dict[str, str] = {
    "1": "需求拆解",
    "2": "技术选型",
    "3": "架构/接口/界面",
    "4a": "界面骨架",
    "4b": "编码接线",
    "5": "测试生成",
    "6": "三轴评审",
    "7": "运维排障",
    "8": "文档同步",
}

# 合法转移表（显式）。reverse 边即回流。
# 每条边：(from, to) -> 是否跨闸门（跨闸门需重置目标闸门）
TRANSITIONS: Dict[str, List[str]] = {
    "1": ["2"],
    "2": ["3", "1"],                 # 2->1 回流
    "3": ["4a", "2"],                # 3->2 回流
    "4a": ["4b", "3"],               # 4a->3 设计回边（轻量）
    "4b": ["5", "4b"],               # 4b->4b 测试失败回流（自环）
    "5": ["6", "4b"],                # 5->4b 测试失败回流
    "6": ["7", "3", "4b"],           # 6->3 设计回流 / 6->4b 实现回流
    "7": ["8", "3"],                 # 7->3 设计缺陷回流
    "8": ["done"],
    "done": [],
}

# 轻量设计回边单独计数，不计入全局 6 次
DESIGN_BACKFLOW_EDGES = {"4a->3"}
PER_EDGE_LIMIT = 3
GLOBAL_BACKFLOW_LIMIT = 6
DESIGN_BACKFLOW_LIMIT = 3


# ---------------------------------------------------------------------------
# 产物
# ---------------------------------------------------------------------------

@dataclass
class AcceptanceCriterion:
    """验收标准，带稳定 ID 与覆盖它的产物指针。"""
    id: str                              # US1-AC1
    text: str
    source: str = ""                     # 00-requirements.md#验收标准
    derived: List[str] = field(default_factory=list)  # 引用它的产物节（机器指针）
    status: str = "pending"              # pending | covered | verified

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AcceptanceCriterion":
        return cls(**d)


@dataclass
class Artifact:
    """产物：文件 + 哈希 + 覆盖的 AC 集合。"""
    path: str                            # 相对流水线目录
    hash: str = ""                       # sha256
    stage: str = ""
    covers: List[str] = field(default_factory=list)   # AC id 列表
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Artifact":
        return cls(**d)


@dataclass
class Gate:
    """闸门：状态 + 证据 + 授权范围。"""
    number: int
    status: str = "pending"              # pending | approved | waived | timed_out
    approved_by: str = ""
    approved_at: str = ""
    evidence: List[str] = field(default_factory=list)
    scope: str = ""                      # 授权范围，防"一次同意永久有效"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Gate":
        return cls(**d)


@dataclass
class Backflow:
    """回流计数，按边 + 全局 + 设计回边分开。"""
    edges: Dict[str, int] = field(default_factory=dict)
    total: int = 0
    design_edges: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Backflow":
        return cls(**d)


# ---------------------------------------------------------------------------
# 流水线状态（单一事实源）
# ---------------------------------------------------------------------------

@dataclass
class PipelineState:
    """流水线的唯一状态。所有写操作经 StateMachine + AuditLog。"""
    version: str = "1.0.0"
    project_root: str = ""
    pipeline_dir: str = "docs/pipeline"
    stage: str = "1"
    stage_status: str = "in_progress"    # in_progress | blocked_on_gate | done
    gates: Dict[str, Gate] = field(default_factory=dict)
    artifacts: Dict[str, Artifact] = field(default_factory=dict)
    acs: Dict[str, AcceptanceCriterion] = field(default_factory=dict)
    backflow: Backflow = field(default_factory=Backflow)
    env: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["gates"] = {k: v.to_dict() if isinstance(v, Gate) else v for k, v in self.gates.items()}
        d["artifacts"] = {k: v.to_dict() if isinstance(v, Artifact) else v for k, v in self.artifacts.items()}
        d["acs"] = {k: v.to_dict() if isinstance(v, AcceptanceCriterion) else v for k, v in self.acs.items()}
        d["backflow"] = self.backflow.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PipelineState":
        gates = {k: Gate.from_dict(v) if isinstance(v, dict) else v for k, v in d.get("gates", {}).items()}
        artifacts = {k: Artifact.from_dict(v) if isinstance(v, dict) else v for k, v in d.get("artifacts", {}).items()}
        acs = {k: AcceptanceCriterion.from_dict(v) if isinstance(v, dict) else v for k, v in d.get("acs", {}).items()}
        backflow = Backflow.from_dict(d.get("backflow", {}))
        known = {"version", "project_root", "pipeline_dir", "stage", "stage_status",
                 "env", "created_at", "updated_at"}
        kwargs = {k: v for k, v in d.items() if k in known}
        return cls(gates=gates, artifacts=artifacts, acs=acs, backflow=backflow, **kwargs)

    def gate(self, number: int) -> Gate:
        key = str(number)
        if key not in self.gates:
            self.gates[key] = Gate(number=number)
        return self.gates[key]

    # --- 序列化到磁盘 ---
    @classmethod
    def load(cls, path: Path) -> "PipelineState":
        if not path.exists():
            raise FileNotFoundError(f"状态文件不存在: {path}（先运行 init）")
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        self.updated_at = now()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)  # 原子写

    # --- 查询 ---
    def is_backflow(self, frm: str, to: str) -> bool:
        """按拓扑序判断是否为回流边。"""
        try:
            return STAGES.index(to) <= STAGES.index(frm)
        except ValueError:
            return False
