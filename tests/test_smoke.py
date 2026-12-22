"""自测：不需要 pytest，直接 python tests/test_smoke.py 即可。"""
import sys
import tempfile
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from pipeline_eng.core import Pipeline
from pipeline_eng.state_machine import StateError
from pipeline_eng.scheduler import TicketGraph


PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pdir = root / "docs" / "pipeline"
        p = Pipeline(pdir, root)

        print("\n[1] 初始化与状态")
        p.init(str(root))
        check("初始阶段=1", p.state.stage == "1")
        check("合法下一步=[2]", p.sm().legal_targets() == ["2"])
        check("审计链 genesis OK", p.audit_verify()["ok"])
        (pdir / "probe.md").write_text("a", encoding="utf-8")
        p.stamp("probe.md")
        (pdir / "probe.md").write_text("b", encoding="utf-8")
        stale = p.status()["stale_artifacts"]
        check("status 报告内容变化产物", any(x["path"] == "probe.md" for x in stale), str(stale))
        p.stamp("probe.md")

        print("\n[2] 闸门阻塞（不可越过）")
        try:
            p.transition("2")
            check("闸门1未过不得转移", False, "竟然通过了")
        except StateError as e:
            check("闸门1未过不得转移", e.code == "GATE_BLOCKED", e.code)

        print("\n[3] AC 与细粒度失效")
        p.add_ac("US1-AC1", "用户能登录", derived=["02-architecture.md#5", "04-tests.md#覆盖映射"])
        p.add_ac("US2-AC1", "能搜索", derived=["02-architecture.md#6"])
        inv = p.invalidate(["US1-AC1"])
        affected = {i.artifact_path for i in inv}
        check("失效只命中引用US1-AC1的产物", affected == {"02-architecture.md", "04-tests.md"}, str(affected))
        check("US2-AC1 的产物未被误伤", "02-architecture.md#6" not in str(inv))
        cov = p.graph().ac_coverage()
        check("覆盖率报告", cov["total_acs"] == 2 and cov["covered_acs"] == 2, str(cov))

        print("\n[4] 闸门确认与转移")
        p.approve_gate(1, by="alice", evidence=["00-requirements.md"], scope="闸门1当次")
        r = p.transition("2")
        check("闸门通过后转移成功", r.to == "2" and not r.is_backflow)
        try:
            p.transition("1")
            check("2->1 回流需计数", True)
            check("回流边计数=1", p.state.backflow.edges.get("2->1") == 1)
        except StateError as e:
            check("2->1 回流需计数", False, e.code)

        print("\n[5] 轻量设计回边单独计数")
        # 从阶段 1 重新推进到 4a（闸门仅测试用途，用 force 前进）
        for tgt in ["2", "3", "4a"]:
            p.transition(tgt, force=True)
        before_total = p.state.backflow.total
        p.transition("3")  # 4a->3 设计回边，无需闸门（本身是回流）
        check("4a->3 记为设计回边", p.state.backflow.design_edges.get("4a->3") == 1)
        check("设计回边不计入全局",
              p.state.backflow.total == before_total,
              f"total={p.state.backflow.total} before={before_total}")

        print("\n[6] 审计链防篡改")
        # force 初始化只重建 state，应保留并续接已有审计链
        p.init(str(root), force=True)
        v_after_force = p.audit_verify()
        check("init --force 后审计链仍连续", v_after_force["ok"], str(v_after_force))
        v = p.audit_verify()
        check("审计链 OK", v["ok"], str(v))
        # 篡改一条记录
        audit_file = p.audit_path
        lines = audit_file.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[1])
        rec["payload"]["by"] = "mallory"
        lines[1] = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        p2 = Pipeline(pdir, root)
        v2 = p2.audit_verify()
        check("篡改被检测", not v2["ok"] and "hash" in v2["reason"], str(v2))

        print("\n[7] 草案机制")
        p3 = Pipeline(pdir, root)
        dm = p3.drafts()
        p3.state.acs.clear()
        dm.create("arch-draft", "# 架构草案\n内容", target="02-architecture.md")
        check("草案创建", len(dm.list()) == 1)
        check("草案不在 artifacts", "02-architecture.md" not in p3.state.artifacts)
        # 闸门未过不得 promote
        try:
            dm.promote("arch-draft", gate_no=5)
            check("闸门未过不得 promote", False)
        except StateError as e:
            check("闸门未过不得 promote", e.code == "DRAFT_GATE_BLOCKED")

        print("\n[8] Ticket DAG 调度")
        tf = root / "tickets.json"
        tf.write_text(json.dumps({
            "T-01": {"deps": [], "estimate": 20},
            "T-02": {"deps": ["T-01"], "estimate": 10},
            "T-03": {"deps": ["T-01"], "estimate": 15},
            "T-04": {"deps": ["T-02", "T-03"], "estimate": 5},
        }), encoding="utf-8")
        g = TicketGraph.load(tf)
        check("图无问题", not g.validate(), str(g.validate()))
        plan = g.plan()
        check("T-02/T-03 同层可并行", "T-02" in plan["levels"][1]["tickets"] and "T-03" in plan["levels"][1]["tickets"])
        check("加速比合理", plan["speedup"] > 1, str(plan["speedup"]))
        plan_serial = g.plan(parallel=False)
        check("serial 模式加速比为 1", plan_serial["speedup"] == 1.0, str(plan_serial))

        # 环检测
        tf2 = root / "cycle.json"
        tf2.write_text(json.dumps({"A": {"deps": ["B"]}, "B": {"deps": ["A"]}}), encoding="utf-8")
        g2 = TicketGraph.load(tf2)
        check("环被检测", any("环" in x for x in g2.validate()), str(g2.validate()))

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
