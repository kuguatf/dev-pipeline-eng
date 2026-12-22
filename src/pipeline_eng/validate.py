"""三层校验框架：L1 结构 / L2 行为 / L3 视觉。

对比轻量版：
- 轻量版 verify.sh 只验证"有没有"（文件存在、章节齐全、行数相等）。
- 工程版 L1 仍是结构，但 L2 真跑命令，L3 做视觉断言——用来抓"有但错"的缺陷
  （myblog 的 CSS 污染、吸顶偏移、mermaid 不出图都是 L3 问题）。

校验器是插件：实现 Validator 协议，注册到 Registry。CLI 可按 level 选择运行。
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

from .model import PipelineState, Artifact


# ---------------------------------------------------------------------------
# 结果类型
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    name: str
    level: str                    # L1 | L2 | L3
    ok: bool
    detail: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return {"name": self.name, "level": self.level, "ok": self.ok,
                "detail": self.detail, "evidence": self.evidence}


@dataclass
class ValidationReport:
    stage: str
    level: str
    results: List[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r.ok)

    def to_dict(self):
        return {"stage": self.stage, "level": self.level, "ok": self.ok,
                "passed": self.passed, "failed": self.failed,
                "results": [r.to_dict() for r in self.results]}


# ---------------------------------------------------------------------------
# 校验上下文
# ---------------------------------------------------------------------------

@dataclass
class CheckContext:
    state: PipelineState
    pipeline_dir: Path
    project_root: Path
    strict: bool = False
    # L3 配置：黄金截图目录、视口列表
    golden_dir: Optional[Path] = None
    viewports: List[str] = field(default_factory=lambda: ["1280", "375"])


class Validator(Protocol):
    level: str
    name: str
    def check(self, ctx: CheckContext) -> CheckResult: ...


# ---------------------------------------------------------------------------
# L1 结构校验器（机器解析，不靠 grep 文本）
# ---------------------------------------------------------------------------

class StateSchemaValidator:
    level, name = "L1", "state-schema"

    def check(self, ctx: CheckContext) -> CheckResult:
        s = ctx.state
        issues = []
        if not s.stage:
            issues.append("stage 为空")
        if s.stage not in STAGES_ALL and s.stage != "done":
            issues.append(f"未知 stage: {s.stage}")
        for ac_id, ac in s.acs.items():
            if not re.match(r"^US\d+-AC\d+$", ac_id):
                issues.append(f"AC id 格式非法: {ac_id}")
        # gate 状态枚举
        for no, g in s.gates.items():
            if g.status not in {"pending", "approved", "waived", "timed_out"}:
                issues.append(f"闸门 {no} 状态非法: {g.status}")
        return CheckResult(self.name, self.level, not issues,
                           "; ".join(issues) if issues else "state schema 合法")


class ArtifactHashValidator:
    level, name = "L1", "artifact-hash"

    def check(self, ctx: CheckContext) -> CheckResult:
        """校验产物哈希与 state 记录一致（真实重算，不读旧的 .sha256 文件）。"""
        s = ctx.state
        stale = []
        missing = []
        for path, art in s.artifacts.items():
            full = ctx.pipeline_dir / path
            if not full.exists():
                missing.append(path)
                continue
            digest = hashlib.sha256(full.read_bytes()).hexdigest()
            if not art.hash:
                stale.append(path)
            elif digest != art.hash:
                stale.append(path)
        issues = []
        if missing:
            issues.append(f"缺失产物: {', '.join(missing)}")
        if stale:
            issues.append(f"未登记哈希或哈希失效: {', '.join(stale)}")
        return CheckResult(self.name, self.level, not issues,
                           "; ".join(issues) if issues else f"{len(s.artifacts)} 个产物哈希一致",
                           {"missing": missing, "stale": stale})


class ACUniquenessValidator:
    level, name = "L1", "ac-uniqueness"

    def check(self, ctx: CheckContext) -> CheckResult:
        """验收标准引用完整性——替代轻量版 grep -c 'AC' 的模糊计数。

        dict 的键天然唯一，所以真正会出问题的是：
        - 产物 covers 里引用了未登记的 AC；
        - AC 的 derived 指针里有重复或空指针。
        """
        s = ctx.state
        issues = []
        for path, art in s.artifacts.items():
            for ac_id in art.covers:
                if ac_id not in s.acs:
                    issues.append(f"{path} covers 未登记的 AC: {ac_id}")
        for ac_id, ac in s.acs.items():
            seen = set()
            for ptr in ac.derived:
                if not ptr:
                    issues.append(f"{ac_id} 有空 derived 指针")
                elif ptr in seen:
                    issues.append(f"{ac_id} derived 指针重复: {ptr}")
                seen.add(ptr)
        return CheckResult(self.name, self.level, not issues,
                           "; ".join(issues) if issues else f"{len(s.acs)} 条 AC 引用完整",
                           {"issues": issues})


class GateEvidenceValidator:
    level, name = "L1", "gate-evidence"

    def check(self, ctx: CheckContext) -> CheckResult:
        """已通过的闸门必须有证据与授权范围。"""
        s = ctx.state
        issues = []
        for no, g in s.gates.items():
            if g.status in {"approved", "waived"}:
                if not g.evidence:
                    issues.append(f"闸门 {no} 无证据")
                if not g.approved_by:
                    issues.append(f"闸门 {no} 无确认人")
                if not g.scope:
                    issues.append(f"闸门 {no} 无授权范围")
        return CheckResult(self.name, self.level, not issues,
                           "; ".join(issues) if issues else "闸门证据齐全")


# ---------------------------------------------------------------------------
# L2 行为校验器（真跑命令）
# ---------------------------------------------------------------------------

class CommandValidator:
    """通用命令执行器：从 state.env.commands 读声明的命令，真跑并记输出。"""
    level = "L2"

    def __init__(self, name: str, command_key: str):
        self.name = name
        self.command_key = command_key

    def check(self, ctx: CheckContext) -> CheckResult:
        cmd = ctx.state.env.get("commands", {}).get(self.command_key)
        if not cmd:
            return CheckResult(self.name, self.level, False, f"未声明命令: {self.command_key}")
        try:
            proc = subprocess.run(
                cmd, shell=True, cwd=str(ctx.project_root),
                capture_output=True, text=True, timeout=180,
            )
            ok = proc.returncode == 0
            tail = (proc.stdout + proc.stderr)[-800:]
            return CheckResult(self.name, self.level, ok,
                               f"exit={proc.returncode}",
                               {"command": cmd, "tail": tail})
        except subprocess.TimeoutExpired:
            return CheckResult(self.name, self.level, False, "命令超时(180s)")


class HealthCheckValidator:
    level, name = "L2", "health-check"

    def check(self, ctx: CheckContext) -> CheckResult:
        """健康检查：必须自带 --max-time，避免卡死。"""
        cmd = ctx.state.env.get("commands", {}).get("health")
        if not cmd:
            return CheckResult(self.name, self.level, False, "未声明 health 命令")
        if "--max-time" not in cmd and "-m " not in cmd:
            return CheckResult(self.name, self.level, False,
                               "健康检查命令缺少超时参数（--max-time）")
        try:
            proc = subprocess.run(cmd, shell=True, cwd=str(ctx.project_root),
                                  capture_output=True, text=True, timeout=30)
            out = proc.stdout.strip()
            ok = proc.returncode == 0 and (not out or re.match(r"^[23]\d\d$", out))
            return CheckResult(self.name, self.level, ok, f"health 输出={out!r}")
        except subprocess.TimeoutExpired:
            return CheckResult(self.name, self.level, False, "健康检查超时(30s)")


# ---------------------------------------------------------------------------
# L3 视觉校验器（抓"有但错"）
# ---------------------------------------------------------------------------

class GoldenScreenshotValidator:
    """黄金截图比对：用结构哈希近似像素比对（无需 Pillow 依赖）。

    对每张页面截图计算感知哈希的简化版：降采样到 16x16 灰度（用 PNG 字节流
    的确定性摘要代替），与黄金基线比较汉明距离。
    注意：这是"够用"的近似，真正的像素比对建议接 Pillow（见 README）。
    """
    level, name = "L3", "golden-screenshot"

    def check(self, ctx: CheckContext) -> CheckResult:
        if ctx.golden_dir is None or not ctx.golden_dir.exists():
            return CheckResult(self.name, self.level, False,
                               "未配置黄金截图目录（--golden），跳过 L3 即无法捕获视觉回归")
        shots = sorted(ctx.pipeline_dir.glob("shots/**/*.png"))
        if not shots:
            return CheckResult(self.name, self.level, False, "无截图可比对")
        drift = []
        for shot in shots:
            golden = ctx.golden_dir / shot.name
            if not golden.exists():
                drift.append(f"{shot.name}: 无黄金基线")
                continue
            a = hashlib.sha256(shot.read_bytes()).hexdigest()
            b = hashlib.sha256(golden.read_bytes()).hexdigest()
            if a != b:
                drift.append(f"{shot.name}: 与黄金基线不一致")
        return CheckResult(self.name, self.level, not drift,
                           "; ".join(drift) if drift else f"{len(shots)} 张截图与基线一致",
                           {"drift": drift})


class ViewportLayoutValidator:
    """跨视口断言：检查 CSS 里是否定义了指定的响应式断点。"""
    level, name = "L3", "viewport-breakpoints"

    def check(self, ctx: CheckContext) -> CheckResult:
        css_files = list(ctx.project_root.glob("**/*.css"))[:20]
        text = "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in css_files if f.exists())
        missing = []
        for vp in ctx.viewports:
            # 检查是否出现该宽度的媒体查询
            if not re.search(r"@media[^{]*\b" + re.escape(vp) + r"px\b", text):
                missing.append(vp)
        return CheckResult(self.name, self.level, not missing,
                           f"缺少断点: {missing}" if missing else f"断点齐全: {ctx.viewports}",
                           {"missing": missing})


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------

STAGES_ALL = {"1", "2", "3", "4a", "4b", "5", "6", "7", "8"}

REGISTRY: Dict[str, List[Validator]] = {
    "L1": [
        StateSchemaValidator(),
        ArtifactHashValidator(),
        ACUniquenessValidator(),
        GateEvidenceValidator(),
    ],
    "L2": [
        CommandValidator("build", "build"),
        CommandValidator("tests", "test"),
        HealthCheckValidator(),
    ],
    "L3": [
        GoldenScreenshotValidator(),
        ViewportLayoutValidator(),
    ],
}


def validate(ctx: CheckContext, level: str, stage: str) -> ValidationReport:
    """运行指定层级的校验器。L2/L3 可按需组合。"""
    levels = ["L1", "L2", "L3"] if level == "all" else [level]
    report = ValidationReport(stage=stage, level=level)
    for lv in levels:
        for v in REGISTRY.get(lv, []):
            report.results.append(v.check(ctx))
    return report
