"""哈希链审计日志：append-only，防篡改。

每条记录 = {seq, prev_hash, event, payload, ts, hash}
hash = sha256(canonical_json(record_without_hash))
改任何历史记录 → 后续所有 hash 校验失败。

对比轻量版：轻量版的 state.md 变更日志是"只追加"的口头约定，可以手改；
工程版用密码学保证，任何人改了历史都能被 audit verify 检测出来。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from .model import now


GENESIS = "0" * 64


def _canonical(obj: Dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(obj: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


@dataclass
class AuditEntry:
    seq: int
    prev_hash: str
    event: str
    payload: Dict[str, Any]
    ts: str
    hash: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self._entries: List[AuditEntry] = []

    def load(self) -> "AuditLog":
        if not self.path.exists():
            return self
        self._entries = [
            AuditEntry.from_dict(json.loads(line))
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return self

    @property
    def entries(self) -> List[AuditEntry]:
        return list(self._entries)

    def append(self, event: str, payload: Dict[str, Any]) -> AuditEntry:
        prev = self._entries[-1].hash if self._entries else GENESIS
        seq = len(self._entries) + 1
        base = {
            "seq": seq,
            "prev_hash": prev,
            "event": event,
            "payload": payload,
            "ts": now(),
        }
        entry = AuditEntry(**base, hash=_hash(base))
        self._entries.append(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(_canonical(entry.to_dict()) + "\n")
        return entry

    def verify(self) -> Dict[str, Any]:
        """校验整条链。返回 {ok, broken_at, reason}。"""
        prev = GENESIS
        for i, e in enumerate(self._entries, start=1):
            if e.seq != i:
                return {"ok": False, "broken_at": i, "reason": f"seq 不连续: 期望 {i}, 实际 {e.seq}"}
            if e.prev_hash != prev:
                return {"ok": False, "broken_at": i, "reason": "prev_hash 不匹配（历史被改）"}
            base = {"seq": e.seq, "prev_hash": e.prev_hash, "event": e.event,
                    "payload": e.payload, "ts": e.ts}
            if e.hash != _hash(base):
                return {"ok": False, "broken_at": i, "reason": "hash 不匹配（记录被改）"}
            prev = e.hash
        return {"ok": True, "broken_at": None, "reason": None, "entries": len(self._entries)}

    def tail(self, n: int = 10) -> List[AuditEntry]:
        return self._entries[-n:]
