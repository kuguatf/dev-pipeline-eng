"""dev-pipeline-eng CLI — 工程版流水线命令行工具。

用法示例：
  python -m pipeline_eng init --dir docs/pipeline --project-root .
  python -m pipeline_eng status --dir docs/pipeline
  python -m pipeline_eng ac add --dir docs/pipeline --id US1-AC1 --text "..."
  python -m pipeline_eng gate approve --dir docs/pipeline --gate 1 --by alice \
      --evidence 00-requirements.md --scope "闸门1当次"
  python -m pipeline_eng transition --dir docs/pipeline --to 2
  python -m pipeline_eng validate --dir docs/pipeline --level all
  python -m pipeline_eng audit verify --dir docs/pipeline
  python -m pipeline_eng invalidate --dir docs/pipeline --ac US1-AC1
  python -m pipeline_eng draft list --dir docs/pipeline
  python -m pipeline_eng tickets plan --dir docs/pipeline --file tickets.json
  python -m pipeline_eng render --dir docs/pipeline     # 人可读状态
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .core import Pipeline
from .state_machine import StateError
from .drafts import DraftManager
from .scheduler import TicketGraph, GraphError


def _pipeline(args) -> Pipeline:
    return Pipeline(Path(args.dir), Path(args.project_root) if args.project_root else None)


def _print(obj, *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    elif isinstance(obj, dict) and "render" in obj:
        print(obj["render"])
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_init(args, p: Pipeline):
    s = p.init(args.project_root or "", force=args.force)
    _print({"ok": True, "state": str(p.state_path), "stage": s.stage})


def cmd_status(args, p: Pipeline):
    _print(p.status(), as_json=args.json)


def cmd_next(args, p: Pipeline):
    """agent 的下一步指令：机器可读的 {action, blocked, ...}。

    agent 的循环就是：读 next → 执行 action → 再读 next。
    """
    s = p.status()
    out = {"stage": s["stage"], "blocked": True, "action": None, "message": ""}
    if s["gate_blocker"] is not None:
        out.update({
            "blocked": True,
            "action": "await_gate",
            "gate": s["gate_blocker"],
            "message": f"闸门 {s['gate_blocker']} 未通过：展示证据给用户，等确认后跑 "
                       f"gate approve --gate {s['gate_blocker']} --by <who> --evidence <path> --scope <scope>",
        })
    elif s["legal_targets"]:
        out.update({
            "blocked": False,
            "action": "transition",
            "to": s["legal_targets"][0],
            "message": f"可推进到 {s['legal_targets'][0]}：先 validate --level L1，再 transition --to {s['legal_targets'][0]}",
        })
    else:
        out.update({"blocked": False, "action": "done", "message": "流水线已到终态"})
    # 附加：有失效产物提醒先重跑
    stale = [r["path"] for r in s.get("stale_artifacts", [])] if isinstance(s.get("stale_artifacts"), list) else []
    if stale:
        out["stale_artifacts"] = stale
    _print(out, as_json=True)


def cmd_render(args, p: Pipeline):
    """人可读状态卡（对比：轻量版直接 cat state.md，这里由渲染层生成）。"""
    s = p.status()
    lines = [
        f"# 流水线状态卡",
        "",
        f"- 阶段：{s['stage']} · {s['stage_name']}",
        f"- 状态：{s['stage_status']}",
        f"- 合法下一步：{', '.join(s['legal_targets']) or '（终态）'}",
        f"- 阻塞闸门：{s['gate_blocker'] or '无'}",
        f"- AC：{s['acs']} 条 ｜ 覆盖率：{s['coverage']['coverage_pct']}%",
        f"- 产物：{s['artifacts']} 个 ｜ 草案：{len(s['drafts'])} 份",
        f"- 审计链：{'OK' if s['audit_chain']['ok'] else '损坏!'}",
        f"- 回流：total={s['backflow']['total']} edges={s['backflow']['edges']}",
        "",
        "## 闸门",
    ]
    for no, g in s["gates"].items():
        lines.append(f"- 闸门 {no}: {g['status']} by={g['approved_by'] or '—'} scope={g['scope'] or '—'}")
    if s["graph_problems"]:
        lines += ["", "## 图问题"] + [f"- {x}" for x in s["graph_problems"]]
    _print({"render": "\n".join(lines)})


def cmd_ac(args, p: Pipeline):
    if args.ac_action == "add":
        p.add_ac(args.id, args.text, derived=args.derived)
        _print({"ok": True, "id": args.id})
    elif args.ac_action == "list":
        _print({k: v.to_dict() for k, v in p.state.acs.items()}, as_json=args.json)
    elif args.ac_action == "coverage":
        _print(p.graph().ac_coverage())


def cmd_gate(args, p: Pipeline):
    evidence = args.evidence or []
    if args.gate_action == "approve":
        p.approve_gate(args.gate, by=args.by, evidence=evidence, scope=args.scope or "")
        _print({"ok": True, "gate": args.gate, "status": "approved"})
    elif args.gate_action == "waive":
        p.waive_gate(args.gate, by=args.by, reason=args.reason or "", evidence=evidence)
        _print({"ok": True, "gate": args.gate, "status": "waived"})


def cmd_transition(args, p: Pipeline):
    r = p.transition(args.to, force=args.force)
    _print({"ok": True, "from": r.frm, "to": r.to,
            "backflow": r.is_backflow, "edge": r.backflow_edge,
            "reset_gates": r.reset_gates})


def cmd_stamp(args, p: Pipeline):
    if args.path:
        digest = p.stamp(args.path)
        _print({"ok": True, "path": args.path, "hash": digest})
    else:
        _print({"ok": True, "hashes": p.stamp_all()})


def cmd_validate(args, p: Pipeline):
    report = p.validate(args.level, args.stage, golden=args.golden)
    _print(report.to_dict(), as_json=args.json)
    if not report.ok:
        sys.exit(1)


def cmd_invalidate(args, p: Pipeline):
    out = p.invalidate(args.ac)
    _print({"ok": True, "affected": [i.to_dict() for i in out]})


def cmd_audit(args, p: Pipeline):
    if args.audit_action == "verify":
        _print(p.audit_verify())
    elif args.audit_action == "tail":
        _print([e.to_dict() for e in p.audit.tail(args.n)])


def cmd_draft(args, p: Pipeline):
    dm = p.drafts()
    if args.draft_action == "list":
        _print(dm.list(), as_json=args.json)
    elif args.draft_action == "create":
        path = dm.create(args.name, args.content, target=args.target)
        _print({"ok": True, "path": str(path)})
    elif args.draft_action == "promote":
        dst = dm.promote(args.name, gate_no=args.gate)
        try:
            rel = dst.relative_to(p.dir).as_posix()
        except ValueError:
            raise StateError("BAD_DRAFT_TARGET", f"草案目标必须位于流水线目录内: {dst}")
        # promote 只负责写文件；这里立即重算哈希，避免“文件已出现但 state 未登记”。
        digest = p.stamp(rel)
        _print({"ok": True, "promoted_to": str(dst), "hash": digest,
                "note": "已重算哈希"})
    elif args.draft_action == "discard":
        dm.discard(args.name)
        _print({"ok": True, "discarded": args.name})


def cmd_tickets(args, p: Pipeline):
    g = TicketGraph.load(Path(args.file))
    plan = g.plan(parallel=not args.serial)
    _print(plan, as_json=args.json)
    if plan["problems"]:
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipeline-eng",
        description="dev-pipeline 工程版：显式状态机 + AC 级依赖 + 三层校验 + 哈希链审计",
    )
    parser.add_argument("--dir", default="docs/pipeline", help="流水线目录")
    parser.add_argument("--project-root", default=None, help="项目根目录（命令执行 cwd）")
    parser.add_argument("--json", action="store_true", help="JSON 输出（默认多数命令已是 JSON）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="初始化流水线")
    sp.add_argument("--project-root", default=None)
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("status", help="机器可读状态")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("next", help="agent 的下一步指令（机器可读）")
    sp.set_defaults(func=cmd_next)

    sp = sub.add_parser("render", help="人可读状态卡")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("ac", help="验收标准管理")
    sp.add_argument("ac_action", choices=["add", "list", "coverage"])
    sp.add_argument("--id")
    sp.add_argument("--text")
    sp.add_argument("--derived", nargs="*", default=[])
    sp.set_defaults(func=cmd_ac)

    sp = sub.add_parser("gate", help="闸门操作")
    sp.add_argument("gate_action", choices=["approve", "waive"])
    sp.add_argument("--gate", type=int, required=True)
    sp.add_argument("--by", required=True)
    sp.add_argument("--evidence", nargs="*", default=[])
    sp.add_argument("--scope", default="")
    sp.add_argument("--reason", default="")
    sp.set_defaults(func=cmd_gate)

    sp = sub.add_parser("transition", help="阶段转移（含回流校验）")
    sp.add_argument("--to", required=True)
    sp.add_argument("--force", action="store_true", help="仅测试用，绕过闸门/上限")
    sp.set_defaults(func=cmd_transition)

    sp = sub.add_parser("stamp", help="计算产物哈希")
    sp.add_argument("path", nargs="?")
    sp.set_defaults(func=cmd_stamp)

    sp = sub.add_parser("validate", help="分层校验 L1/L2/L3/all")
    sp.add_argument("--level", default="L1", choices=["L1", "L2", "L3", "all"])
    sp.add_argument("--stage", default=None)
    sp.add_argument("--golden", default=None, help="黄金截图目录（L3）")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("invalidate", help="按 AC 计算细粒度失效")
    sp.add_argument("--ac", nargs="+", required=True)
    sp.set_defaults(func=cmd_invalidate)

    sp = sub.add_parser("audit", help="审计日志")
    sp.add_argument("audit_action", choices=["verify", "tail"])
    sp.add_argument("--n", type=int, default=10)
    sp.set_defaults(func=cmd_audit)

    sp = sub.add_parser("draft", help="闸门期草案")
    sp.add_argument("draft_action", choices=["list", "create", "promote", "discard"])
    sp.add_argument("--name")
    sp.add_argument("--content", default="")
    sp.add_argument("--target", default="")
    sp.add_argument("--gate", type=int)
    sp.set_defaults(func=cmd_draft)

    sp = sub.add_parser("tickets", help="ticket DAG 调度计划")
    sp.add_argument("tickets_action", nargs="?", default="plan", choices=["plan"],
                    help="默认 plan")
    sp.add_argument("--file", required=True)
    sp.add_argument("--serial", action="store_true")
    sp.set_defaults(func=cmd_tickets)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # init 用自身参数；其余用全局
    p = Pipeline(Path(args.dir), Path(args.project_root) if getattr(args, "project_root", None) else None)
    try:
        args.func(args, p)
    except StateError as e:
        print(f"[{e.code}] {e}", file=sys.stderr)
        return 2
    except GraphError as e:
        print(f"[GRAPH_ERROR] {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"[NOT_FOUND] {e}", file=sys.stderr)
        print(f"提示：--dir 默认是相对当前目录的 'docs/pipeline'（当前解析为 {Path(args.dir).resolve()}）。"
              f"请 CD 到项目根（state 在 <项目根>/docs/pipeline/state.json），或用 --dir 指定绝对路径。",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
