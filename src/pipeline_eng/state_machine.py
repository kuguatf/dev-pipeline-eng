"""显式状态机：所有状态变更的唯一入口。

设计要点（对比轻量版）：
- 轻量版：编排器靠 prompt 自己判断"能不能进下一阶段"，容易越过闸门。
- 工程版：状态转换是代码里的显式表，非法转换直接拒绝，不靠模型自觉。

闸门不是"提示"，是状态机的前置条件；回流不是"建议"，是有计数与上限的边。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .model import (
    PipelineState,
    STAGES,
    TRANSITIONS,
    GATE_AFTER,
    DESIGN_BACKFLOW_EDGES,
    PER_EDGE_LIMIT,
    GLOBAL_BACKFLOW_LIMIT,
    DESIGN_BACKFLOW_LIMIT,
    now,
)


class StateError(Exception):
    """非法状态转换。携带机器可读的 code 便于 CLI 与调用方判断。"""
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass
class TransitionResult:
    frm: str
    to: str
    is_backflow: bool
    is_design: bool
    reset_gates: List[int]
    backflow_edge: Optional[str]
    edge_count: int
    global_count: int


class StateMachine:
    """纯逻辑，不碰磁盘。调用方负责 load -> transition -> save + audit。"""

    def __init__(self, state: PipelineState):
        self.s = state

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def legal_targets(self) -> List[str]:
        return list(TRANSITIONS.get(self.s.stage, []))

    def gate_blocker(self) -> Optional[int]:
        """返回当前阻塞的闸门号；无则返回 None。"""
        gate_no = GATE_AFTER.get(self.s.stage)
        if gate_no is None:
            return None
        g = self.s.gate(gate_no)
        if g.status != "approved":
            return gate_no
        return None

    # ------------------------------------------------------------------
    # 转换
    # ------------------------------------------------------------------
    def transition(self, to: str, *, force: bool = False) -> TransitionResult:
        frm = self.s.stage
        if to not in TRANSITIONS.get(frm, []):
            raise StateError(
                "ILLEGAL_TRANSITION",
                f"非法转移 {frm}->{to}。合法目标: {self.legal_targets()}",
            )

        # 1. 闸门检查：仅"前进"需要过闸门；回流恰恰说明当前阶段产物不合格，
        #    若还要求闸门通过，就等于把回流锁死（Ent-RAG 的 2->1 会被闸门 2 挡住）。
        is_backflow = self.s.is_backflow(frm, to)
        blocker = self.gate_blocker()
        if blocker is not None and not is_backflow and not force:
            raise StateError(
                "GATE_BLOCKED",
                f"闸门 {blocker} 未通过（状态 {self.s.gate(blocker).status}），不得前进到 {to}。"
                f"回流边不受闸门阻塞。",
            )
        edge = f"{frm}->{to}" if is_backflow else None
        is_design = edge in DESIGN_BACKFLOW_EDGES if edge else False

        # 2. 回流计数检查
        edge_count = 0
        if is_backflow and edge:
            bucket = self.s.backflow.design_edges if is_design else self.s.backflow.edges
            limit = DESIGN_BACKFLOW_LIMIT if is_design else PER_EDGE_LIMIT
            edge_count = bucket.get(edge, 0) + 1
            if edge_count > limit and not force:
                raise StateError(
                    "BACKFLOW_EDGE_LIMIT",
                    f"回流边 {edge} 第 {edge_count} 次，超过上限 {limit}。需产出 backflow-report。",
                )
            if not is_design and self.s.backflow.total + 1 > GLOBAL_BACKFLOW_LIMIT and not force:
                raise StateError(
                    "BACKFLOW_GLOBAL_LIMIT",
                    f"全局回流将达 {self.s.backflow.total + 1}，超过上限 {GLOBAL_BACKFLOW_LIMIT}。",
                )

        # 3. 跨闸门重置：回流目标早于某个已过闸门 → 该闸门回到 pending
        reset_gates: List[int] = []
        if is_backflow:
            try:
                target_idx = STAGES.index(to)
            except ValueError:
                target_idx = -1
            for stage_name, gate_no in GATE_AFTER.items():
                if stage_name == "done":
                    continue
                try:
                    idx = STAGES.index(stage_name)
                except ValueError:
                    continue
                # 闸门在目标阶段之后（含目标阶段本身）→ 需重过
                if idx >= target_idx and self.s.gate(gate_no).status == "approved":
                    # 轻量设计回边特权：不重置闸门（仅重置目标之后的闸门）
                    if is_design:
                        continue
                    g = self.s.gate(gate_no)
                    g.status = "pending"
                    g.approved_by = ""
                    g.approved_at = ""
                    g.scope = ""
                    reset_gates.append(gate_no)

        # 4. 写入新状态
        self.s.stage = to
        self.s.stage_status = "in_progress"
        if is_backflow and edge:
            bucket = self.s.backflow.design_edges if is_design else self.s.backflow.edges
            bucket[edge] = edge_count
            if not is_design:
                self.s.backflow.total += 1

        return TransitionResult(
            frm=frm, to=to, is_backflow=is_backflow, is_design=is_design,
            reset_gates=reset_gates, backflow_edge=edge,
            edge_count=edge_count, global_count=self.s.backflow.total,
        )

    # ------------------------------------------------------------------
    # 闸门操作
    # ------------------------------------------------------------------
    def approve_gate(self, number: int, *, by: str, evidence: List[str], scope: str) -> None:
        """闸门确认。scope 防止"一次同意永久有效"。"""
        g = self.s.gate(number)
        if g.status == "approved":
            raise StateError("GATE_ALREADY_APPROVED", f"闸门 {number} 已通过")
        if not by:
            raise StateError("GATE_NO_APPROVER", "闸门确认必须记录确认人")
        if not evidence:
            raise StateError("GATE_NO_EVIDENCE", "闸门确认必须附证据（截图/命令输出/路径）")
        g.status = "approved"
        g.approved_by = by
        g.approved_at = now()
        g.evidence = list(evidence)
        g.scope = scope
        self.s.stage_status = "blocked_on_gate"  # 等待下一步时才推进
        # 闸门通过后，状态机允许离开当前阶段；具体推进由 transition 完成

    def waive_gate(self, number: int, *, by: str, reason: str, evidence: List[str]) -> None:
        """闸门豁免（用户明确说不用看）。仍需证据（如截图）。"""
        g = self.s.gate(number)
        g.status = "waived"
        g.approved_by = by
        g.approved_at = now()
        g.scope = f"waived: {reason}"
        g.evidence = list(evidence)
