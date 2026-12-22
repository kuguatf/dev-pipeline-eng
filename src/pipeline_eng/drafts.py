"""草案机制：把闸门等待时间变成有效工作时间。

轻量版：24h 超时只允许只读工作 → 人在睡觉时流水线冻结 8 小时。
工程版：允许生成"可撤销草案"——写 drafts/，不入哈希、不推进状态、不假装已确认。
        用户确认后 promote 为正式产物；拒绝则 discard。

安全不变式：
1. 草案永不进入 state.artifacts（哈希清单）
2. 草案产物头部带 DRAFT 标记
3. promote 前必须校验闸门已 approved
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .model import Artifact, PipelineState, now
from .state_machine import StateMachine, StateError


DRAFT_HEADER = "<!-- DRAFT: 闸门等待期预生成，未确认。promote 前不得视为正式产物。 -->\n"


class DraftManager:
    def __init__(self, pipeline_dir: Path, state: PipelineState):
        self.root = pipeline_dir
        self.drafts = pipeline_dir / "drafts"
        self.state = state

    def create(self, name: str, content: str, *, target: str) -> Path:
        """创建草案。target = 正式产物相对路径（如 02-architecture.md）。"""
        self.drafts.mkdir(parents=True, exist_ok=True)
        path = self.drafts / f"{name}.md"
        meta = {
            "name": name,
            "target": target,
            "created_at": now(),
            "status": "pending",
            "gate": StateMachine(self.state).gate_blocker(),
        }
        path.write_text(
            DRAFT_HEADER + "\n<!-- DRAFT-META " + json.dumps(meta, ensure_ascii=False) + " -->\n\n" + content,
            encoding="utf-8",
        )
        return path

    def list(self) -> List[Dict[str, Any]]:
        out = []
        if not self.drafts.exists():
            return out
        for p in sorted(self.drafts.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            m = re.search(r"<!-- DRAFT-META (.+?) -->", text, re.S)
            meta = json.loads(m.group(1)) if m else {}
            out.append({"file": p.name, **meta})
        return out

    def promote(self, name: str, *, gate_no: int) -> Path:
        """把草案提升为正式产物。前提：闸门已 approved。"""
        g = self.state.gate(gate_no)
        if g.status != "approved":
            raise StateError("DRAFT_GATE_BLOCKED",
                             f"闸门 {gate_no} 状态 {g.status}，不得 promote 草案")
        src = self.drafts / f"{name}.md"
        if not src.exists():
            raise StateError("DRAFT_NOT_FOUND", f"草案不存在: {name}")
        text = src.read_text(encoding="utf-8")
        # 去掉 header 与 meta
        text = re.sub(r"^" + re.escape(DRAFT_HEADER), "", text)
        text = re.sub(r"<!-- DRAFT-META .+? -->\n?", "", text, flags=re.S)
        m = re.search(r'"target":\s*"([^"]+)"', src.read_text(encoding="utf-8"))
        target = m.group(1) if m else f"{name}.md"
        dst = self.root / target
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text.lstrip("\n"), encoding="utf-8")
        # 注册进 state.artifacts，并清空旧哈希；真正的 sha256 由后续
        # `pipeline.py stamp <target>` 计算并落盘（CLI promote 会自动 stamp）。
        art = self.state.artifacts.get(target)
        if art is None:
            art = Artifact(path=target)
            self.state.artifacts[target] = art
        art.hash = ""
        art.updated_at = now()
        return dst

    def discard(self, name: str) -> None:
        src = self.drafts / f"{name}.md"
        if src.exists():
            src.unlink()

    def clear(self) -> None:
        if self.drafts.exists():
            shutil.rmtree(self.drafts)

