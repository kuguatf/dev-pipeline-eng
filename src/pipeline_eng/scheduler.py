"""Ticket DAG 调度器：把 briefs/README.md 的自然语言依赖图机器化。

轻量版：13 个 ticket 串行（Ent-RAG 因无子代理能力），浪费约 60% 时间。
工程版：ticket 依赖是显式 DAG，自动拓扑排序，识别可并行的 frontier；
        无子代理时按 frontier 分批串行，而非全串行。

输入：tickets.json  {"T-01": {"deps": [], "estimate": 20}, ...}
输出：调度计划（层级、可并行组、关键路径）
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .model import now


class GraphError(Exception):
    pass


@dataclass
class Ticket:
    id: str
    deps: List[str] = field(default_factory=list)
    estimate: int = 10          # 分钟，可选，用于关键路径
    status: str = "pending"     # pending | running | done | blocked


@dataclass
class ScheduleLevel:
    level: int
    tickets: List[str]          # 该层可并行
    parallelizable: bool


class TicketGraph:
    def __init__(self, tickets: Dict[str, Ticket]):
        self.t = tickets

    @classmethod
    def load(cls, path: Path) -> "TicketGraph":
        raw = json.loads(path.read_text(encoding="utf-8"))
        tickets = {}
        for tid, spec in raw.items():
            if isinstance(spec, dict):
                tickets[tid] = Ticket(
                    id=tid, deps=spec.get("deps", []),
                    estimate=spec.get("estimate", 10),
                    status=spec.get("status", "pending"),
                )
            else:
                tickets[tid] = Ticket(id=tid, deps=list(spec))
        return cls(tickets)

    def validate(self) -> List[str]:
        """检测悬空依赖与环。"""
        problems = []
        for tid, t in self.t.items():
            for d in t.deps:
                if d not in self.t:
                    problems.append(f"{tid} 依赖不存在的 ticket: {d}")
        # 环检测（DFS 三色）
        color: Dict[str, int] = {}

        def visit(node: str, stack: List[str]) -> None:
            color[node] = 1
            for dep in self.t[node].deps:
                if dep not in self.t:
                    continue
                if color.get(dep) == 1:
                    problems.append(f"检测到环: {' -> '.join(stack + [node, dep])}")
                elif color.get(dep, 0) == 0:
                    visit(dep, stack + [node])
            color[node] = 2

        for tid in self.t:
            if color.get(tid, 0) == 0:
                visit(tid, [])
        return problems

    def topological_levels(self) -> List[ScheduleLevel]:
        """Kahn 算法分层：同层内无依赖，可并行。"""
        remaining = {tid: set(t.deps) for tid, t in self.t.items()}
        done: Set[str] = set()
        levels: List[ScheduleLevel] = []
        lvl = 0
        while remaining:
            ready = sorted(tid for tid, deps in remaining.items() if deps <= done)
            if not ready:
                raise GraphError("依赖图存在环或悬空依赖，无法拓扑排序")
            levels.append(ScheduleLevel(lvl, ready, len(ready) > 1))
            for tid in ready:
                del remaining[tid]
                done.add(tid)
            lvl += 1
        return levels

    def critical_path(self) -> Tuple[List[str], int]:
        """最长路径（按 estimate 加权）。"""
        memo: Dict[str, int] = {}
        parent: Dict[str, Optional[str]] = {}

        def solve(tid: str) -> int:
            if tid in memo:
                return memo[tid]
            best, best_dep = 0, None
            for d in self.t[tid].deps:
                if d in self.t:
                    v = solve(d)
                    if v > best:
                        best, best_dep = v, d
            memo[tid] = best + self.t[tid].estimate
            parent[tid] = best_dep
            return memo[tid]

        end = max(self.t, key=lambda t: solve(t))
        path = []
        cur: Optional[str] = end
        while cur:
            path.append(cur)
            cur = parent.get(cur)
        path.reverse()
        return path, memo[end]

    def plan(self, *, parallel: bool = True) -> Dict[str, Any]:
        problems = self.validate()
        levels = self.topological_levels()
        cp, cp_cost = self.critical_path()
        total = sum(t.estimate for t in self.t.values())
        serial_time = total
        parallel_time = (sum(max(self.t[t].estimate for t in lv.tickets) for lv in levels)
                         if parallel else serial_time)
        note = ("若子代理不可用，按 level 分批串行；同层内顺序可任意。"
                if parallel else "serial 模式：按拓扑层顺序串行执行，总耗时按串行估算。")
        return {
            "tickets": len(self.t),
            "levels": [{"level": lv.level, "tickets": lv.tickets,
                        "parallelizable": lv.parallelizable} for lv in levels],
            "critical_path": cp,
            "critical_path_minutes": cp_cost,
            "serial_minutes": serial_time,
            "ideal_parallel_minutes": parallel_time,
            "speedup": round(serial_time / parallel_time, 2) if parallel_time else 1.0,
            "problems": problems,
            "note": note,
        }
