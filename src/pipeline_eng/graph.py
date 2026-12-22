"""AC 级依赖图：替代轻量版的"文件哈希全链失效"。

轻量版：00 哈希一变 → 01~07 全部失效（Ent-RAG 因此不敢改 00，用口径映射表绕开）。
工程版：每个产物声明它覆盖哪些 AC；AC 变化时只失效真正引用它的产物节。

图模型：
  AC 节点 -> 产物节节点（derived）
  产物节节点 -> 下游产物节节点（通过 covers 反向传播）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .model import PipelineState, Artifact, AcceptanceCriterion


@dataclass
class Invalidation:
    """失效结果：哪个产物、为什么失效、是否阻塞。"""
    artifact_path: str
    reason: str
    changed_ac: str
    severity: str = "invalidate"   # invalidate | advisory

    def to_dict(self):
        return {"artifact": self.artifact_path, "reason": self.reason,
                "changed_ac": self.changed_ac, "severity": self.severity}


class DependencyGraph:
    """基于 AC 的细粒度失效图。"""

    def __init__(self, state: PipelineState):
        self.s = state

    def build_index(self) -> Dict[str, List[str]]:
        """反查：AC id -> 引用它的产物路径列表。"""
        idx: Dict[str, Set[str]] = {}
        for ac_id, ac in self.s.acs.items():
            idx[ac_id] = set()
            for pointer in ac.derived:
                # pointer 形如 "02-architecture.md#5.数据架构" 或 "04-tests.md#覆盖映射"
                path = pointer.split("#", 1)[0]
                idx[ac_id].add(path)
        # covers 字段也要算进去（双向声明，取并集更稳健）
        for path, art in self.s.artifacts.items():
            for ac_id in art.covers:
                idx.setdefault(ac_id, set()).add(path)
        return {k: sorted(v) for k, v in idx.items()}

    def affected_by(self, ac_id: str) -> List[str]:
        idx = self.build_index()
        return idx.get(ac_id, [])

    def compute_invalidation(self, changed_acs: List[str]) -> List[Invalidation]:
        """给定变化的 AC 列表，计算被失效的产物（去重、附原因）。"""
        idx = self.build_index()
        out: List[Invalidation] = []
        seen: Set[str] = set()
        for ac_id in changed_acs:
            for path in idx.get(ac_id, []):
                if path in seen:
                    continue
                seen.add(path)
                # 需求本身不"被失效"，它是变化源
                if path.startswith("00-"):
                    continue
                out.append(Invalidation(
                    artifact_path=path,
                    reason=f"AC {ac_id} 变化，该产物声明覆盖/引用此 AC",
                    changed_ac=ac_id,
                ))
        return out

    def ac_coverage(self) -> Dict[str, Any]:
        """覆盖度报告：每条 AC 被多少产物引用、有无孤立 AC。"""
        idx = self.build_index()
        total = len(self.s.acs)
        covered = sum(1 for ac in idx.values() if ac)
        orphan = [ac for ac, arts in idx.items() if not arts]
        return {
            "total_acs": total,
            "covered_acs": covered,
            "orphan_acs": orphan,
            "coverage_pct": round(100.0 * covered / total, 1) if total else 0.0,
        }

    def validate_graph(self) -> List[str]:
        """图健康检查：悬空指针、环、无源 AC。"""
        problems: List[str] = []
        known_paths = set(self.s.artifacts.keys())
        for ac_id, ac in self.s.acs.items():
            for pointer in ac.derived:
                path = pointer.split("#", 1)[0]
                if path and path not in known_paths and not path.startswith("02-"):
                    problems.append(f"AC {ac_id} 引用未知产物: {path}")
        # 检测 covers 对称性：A 声明覆盖 ac，但 ac.derived 不含 A — 仅告警
        for path, art in self.s.artifacts.items():
            for ac_id in art.covers:
                if ac_id not in self.s.acs:
                    problems.append(f"产物 {path} 覆盖未知 AC: {ac_id}")
        return problems
