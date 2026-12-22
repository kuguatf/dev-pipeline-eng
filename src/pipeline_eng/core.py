"""统一门面：把状态机、依赖图、校验、审计、草案、调度串起来。

这是 CLI 与库调用方的唯一入口。所有写操作遵循：
  load -> 业务操作 -> state.save -> audit.append
保证状态与审计日志同步落盘。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .model import PipelineState, STAGES, STAGE_NAMES, AcceptanceCriterion, Artifact, now
from .state_machine import StateMachine, StateError, TransitionResult
from .graph import DependencyGraph, Invalidation
from .audit import AuditLog
from .validate import CheckContext, ValidationReport, validate as run_validation
from .drafts import DraftManager
from .scheduler import TicketGraph


class Pipeline:
    def __init__(self, pipeline_dir: Path, project_root: Optional[Path] = None):
        self.dir = Path(pipeline_dir)
        self.root = Path(project_root) if project_root else self.dir.parent.parent
        self.state_path = self.dir / "state.json"
        self.audit_path = self.dir / "audit.jsonl"
        self._state: Optional[PipelineState] = None
        self._audit: Optional[AuditLog] = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def init(self, project_root: str = "", *, force: bool = False) -> PipelineState:
        if self.state_path.exists() and not force:
            raise StateError("ALREADY_INIT", "流水线已初始化（--force 可重建）")
        self.dir.mkdir(parents=True, exist_ok=True)
        s = PipelineState(project_root=str(project_root or self.root), pipeline_dir=str(self.dir))
        s.save(self.state_path)
        self._state = s
        # --force 重建 state 时保留已有审计链；直接 new 一个空日志会把 seq=1
        # 追加到旧文件末尾，导致 prev_hash 断裂。
        self._audit = AuditLog(self.audit_path).load()
        self._audit.append("pipeline_init", {"pipeline_dir": str(self.dir), "project_root": s.project_root})
        return s

    @property
    def state(self) -> PipelineState:
        if self._state is None:
            self._state = PipelineState.load(self.state_path)
        return self._state

    @property
    def audit(self) -> AuditLog:
        if self._audit is None:
            self._audit = AuditLog(self.audit_path).load()
        return self._audit

    def sm(self) -> StateMachine:
        return StateMachine(self.state)

    def graph(self) -> DependencyGraph:
        return DependencyGraph(self.state)

    def drafts(self) -> DraftManager:
        return DraftManager(self.dir, self.state)

    # ------------------------------------------------------------------
    # 写操作（都带审计）
    # ------------------------------------------------------------------
    def add_ac(self, ac_id: str, text: str, *, derived: Optional[List[str]] = None) -> None:
        import re
        if not re.match(r"^US\d+-AC\d+$", ac_id):
            raise StateError("BAD_AC_ID", f"AC id 格式非法: {ac_id}（应如 US1-AC1）")
        self.state.acs[ac_id] = AcceptanceCriterion(
            id=ac_id, text=text, derived=list(derived or []),
            source="00-requirements.md#验收标准",
        )
        self.state.save(self.state_path)
        self.audit.append("ac_added", {"id": ac_id, "text": text})

    def stamp(self, path: str) -> str:
        """计算并写入单个产物哈希。"""
        full = self.dir / path
        if not full.exists():
            raise StateError("ARTIFACT_MISSING", f"产物不存在: {path}")
        digest = hashlib.sha256(full.read_bytes()).hexdigest()
        art = self.state.artifacts.get(path) or Artifact(path=path)
        art.hash = digest
        art.updated_at = now()
        self.state.artifacts[path] = art
        self.state.save(self.state_path)
        self.audit.append("artifact_stamped", {"path": path, "hash": digest})
        return digest

    def stamp_all(self) -> Dict[str, str]:
        out = {}
        for path in list(self.state.artifacts.keys()):
            try:
                out[path] = self.stamp(path)
            except StateError:
                out[path] = "MISSING"
        return out

    def approve_gate(self, number: int, *, by: str, evidence: List[str], scope: str) -> None:
        self.sm().approve_gate(number, by=by, evidence=evidence, scope=scope)
        self.state.save(self.state_path)
        self.audit.append("gate_approved", {"gate": number, "by": by,
                                             "evidence": evidence, "scope": scope})

    def waive_gate(self, number: int, *, by: str, reason: str, evidence: List[str]) -> None:
        self.sm().waive_gate(number, by=by, reason=reason, evidence=evidence)
        self.state.save(self.state_path)
        self.audit.append("gate_waived", {"gate": number, "by": by,
                                           "reason": reason, "evidence": evidence})

    def transition(self, to: str, *, force: bool = False) -> TransitionResult:
        result = self.sm().transition(to, force=force)
        self.state.save(self.state_path)
        self.audit.append("stage_transition", {
            "from": result.frm, "to": result.to,
            "is_backflow": result.is_backflow, "edge": result.backflow_edge,
            "edge_count": result.edge_count, "reset_gates": result.reset_gates,
        })
        return result

    def invalidate(self, changed_acs: List[str]) -> List[Invalidation]:
        out = self.graph().compute_invalidation(changed_acs)
        # 把失效产物从"已验证"降级：清哈希，强制重跑
        for inv in out:
            art = self.state.artifacts.get(inv.artifact_path)
            if art:
                art.hash = ""
        self.state.save(self.state_path)
        self.audit.append("artifacts_invalidated", {
            "changed_acs": changed_acs,
            "affected": [i.to_dict() for i in out],
        })
        return out

    def validate(self, level: str = "L1", stage: Optional[str] = None,
                 *, golden: Optional[str] = None) -> ValidationReport:
        ctx = CheckContext(
            state=self.state, pipeline_dir=self.dir, project_root=self.root,
            golden_dir=Path(golden) if golden else None,
        )
        report = run_validation(ctx, level, stage or self.state.stage)
        self.audit.append("validation_run", {
            "level": level, "stage": stage or self.state.stage,
            "ok": report.ok, "passed": report.passed, "failed": report.failed,
        })
        return report

    def audit_verify(self) -> Dict[str, Any]:
        return self.audit.verify()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        s = self.state
        sm = self.sm()
        stale_artifacts = []
        for path, art in s.artifacts.items():
            full = self.dir / path
            if not full.exists():
                stale_artifacts.append({"path": path, "reason": "missing"})
                continue
            digest = hashlib.sha256(full.read_bytes()).hexdigest()
            if not art.hash or digest != art.hash:
                stale_artifacts.append({"path": path, "reason": "unstamped_or_changed"})
        return {
            "stage": s.stage,
            "stage_name": STAGE_NAMES.get(s.stage, s.stage),
            "stage_status": s.stage_status,
            "legal_targets": sm.legal_targets(),
            "gate_blocker": sm.gate_blocker(),
            "gates": {k: v.to_dict() for k, v in s.gates.items()},
            "acs": len(s.acs),
            "artifacts": len(s.artifacts),
            "stale_artifacts": stale_artifacts,
            "backflow": s.backflow.to_dict(),
            "audit_chain": self.audit_verify(),
            "drafts": self.drafts().list(),
            "coverage": self.graph().ac_coverage(),
            "graph_problems": self.graph().validate_graph(),
        }
