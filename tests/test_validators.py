"""校验器与 CLI 自测（覆盖 test_smoke.py 没覆盖的 L1/L2/L3 与 CLI）。"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from pipeline_eng.core import Pipeline

PASS = 0
FAIL = 0
HERE = Path(__file__).parent.parent


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


def run_cli(*args):
    r = subprocess.run(
        [sys.executable, str(HERE / "pipeline.py"), *args],
        capture_output=True, text=True,
    )
    return r


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pdir = root / "docs" / "pipeline"
        p = Pipeline(pdir, root)
        p.init(str(root))

        print("\n[A] L1 — 产物哈希重算")
        (pdir / "02-architecture.md").write_text("# 架构\n", encoding="utf-8")
        p.stamp("02-architecture.md")
        report = p.validate("L1")
        check("L1 全部通过", report.ok, str(report.to_dict())[:300])
        # 改文件但不重算 → 哈希失效
        (pdir / "02-architecture.md").write_text("# 架构（改了）\n", encoding="utf-8")
        report2 = p.validate("L1")
        artifact_result = [r for r in report2.results if r.name == "artifact-hash"][0]
        check("改内容后哈希失效被检出", not artifact_result.ok and "stale" in artifact_result.evidence)

        print("\n[B] L1 — AC 引用完整性 / 闸门证据")
        p.add_ac("US1-AC1", "可登录")
        p.stamp("02-architecture.md")  # 重算 A 步改动后的哈希
        p.state.artifacts["02-architecture.md"].covers = ["US9-AC9"]
        p.state.save(p.state_path)
        rep = p.validate("L1")
        ac_r = [r for r in rep.results if r.name == "ac-uniqueness"][0]
        check("covers 引用未登记 AC 被检出", not ac_r.ok, ac_r.detail)
        p.state.artifacts["02-architecture.md"].covers = ["US1-AC1"]
        p.state.save(p.state_path)
        p.approve_gate(1, by="bob", evidence=["00-requirements.md"], scope="闸门1")
        rep = p.validate("L1")
        check("闸门证据齐全后 L1 通过", rep.ok, str([r.to_dict() for r in rep.results if not r.ok]))

        print("\n[B2] L1 — 空哈希视为未登记")
        p.state.artifacts["02-architecture.md"].hash = ""
        p.state.save(p.state_path)
        rep = p.validate("L1")
        hash_r = [r for r in rep.results if r.name == "artifact-hash"][0]
        check("空哈希被检出", not hash_r.ok and "未登记" in hash_r.detail, hash_r.detail)
        p.stamp("02-architecture.md")

        print("\n[C] L2 — 命令执行")
        # 声明一个永远成功的 build 命令
        p.state.env["commands"] = {
            "build": "true",
            "test": "false",
            "health": "echo 200",
        }
        p.state.save(p.state_path)
        rep = p.validate("L2")
        build_r = [r for r in rep.results if r.name == "build"][0]
        test_r = [r for r in rep.results if r.name == "tests"][0]
        check("L2 build 成功", build_r.ok)
        check("L2 test 失败被检出", not test_r.ok)
        # health 命令缺少超时参数应被拒
        p.state.env["commands"]["health"] = "curl http://127.0.0.1:1/"
        p.state.save(p.state_path)
        rep2 = p.validate("L2")
        health_r = [r for r in rep2.results if r.name == "health-check"][0]
        check("health 缺超时参数被拒", not health_r.ok)

        print("\n[D] L3 — 响应式断点")
        (root / "app.css").write_text("@media (max-width: 375px) { body {} }\n@media (min-width: 1280px) {}\n", encoding="utf-8")
        rep = p.validate("L3")
        vp = [r for r in rep.results if r.name == "viewport-breakpoints"][0]
        check("两个断点齐全", vp.ok, vp.detail)
        (root / "app.css").write_text("@media (max-width: 375px) {}\n", encoding="utf-8")
        rep2 = p.validate("L3")
        vp2 = [r for r in rep2.results if r.name == "viewport-breakpoints"][0]
        check("缺 1280 断点被检出", not vp2.ok)

        print("\n[E] CLI 端到端")
        r = run_cli("--dir", str(pdir), "status")
        check("CLI status 退出 0", r.returncode == 0, r.stderr[:200])
        check("CLI status 输出 JSON", json.loads(r.stdout)["stage"] == "1")
        r2 = run_cli("--dir", str(pdir), "transition", "--to", "2")
        # 闸门 1 已 approved → 可前进
        check("CLI transition 成功", r2.returncode == 0, r2.stderr[:200])
        r3 = run_cli("--dir", str(pdir), "transition", "--to", "3")
        # 闸门 2 未过 → 拒绝
        check("CLI 闸门未过被拒且退出非 0", r3.returncode != 0 and "GATE_BLOCKED" in r3.stderr, r3.stderr[:200])
        r4 = run_cli("--dir", str(pdir), "audit", "verify")
        check("CLI audit verify OK", json.loads(r4.stdout)["ok"])

        print("\n[E2] CLI draft promote + 自动 stamp")
        rc = run_cli("--dir", str(pdir), "draft", "create", "--name", "doc-draft",
                     "--content", "# 草案产物\n", "--target", "02-draft.md")
        check("CLI draft create", rc.returncode == 0, rc.stderr[:200])
        rp = run_cli("--dir", str(pdir), "draft", "promote", "--name", "doc-draft", "--gate", "1")
        check("CLI draft promote", rp.returncode == 0, rp.stderr[:300])
        check("promote 自动写入哈希", json.loads(rp.stdout).get("hash") != "", rp.stdout[:200])
        check("promote 产物存在", (pdir / "02-draft.md").exists())

        print("\n[F] CLI tickets（回归：曾缺 plan 子动作）")
        tf = root / "tickets.json"
        tf.write_text(json.dumps({
            "T-01": {"deps": [], "estimate": 20},
            "T-02": {"deps": ["T-01"], "estimate": 10},
            "T-03": {"deps": ["T-01"], "estimate": 15},
        }), encoding="utf-8")
        ra = run_cli("--dir", str(pdir), "tickets", "plan", "--file", str(tf))
        check("tickets plan 可运行", ra.returncode == 0 and "levels" in ra.stdout, ra.stderr[:200])
        rb = run_cli("--dir", str(pdir), "tickets", "--file", str(tf))
        check("tickets 省略 action 默认 plan", rb.returncode == 0, rb.stderr[:200])

        print("\n[G] CLI next（agent 的下一步指令）")
        rn = run_cli("--dir", str(pdir), "next")
        nd = json.loads(rn.stdout)
        # 此时处于阶段 2 且闸门 2 pending → next 应返回 await_gate
        check("next 返回可解析的 JSON", rn.returncode == 0 and "action" in nd, rn.stderr[:200])
        check("闸门未过时 next=await_gate 且带 gate 号",
              nd.get("action") == "await_gate" and nd.get("gate") == 2,
              str(nd)[:200])

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
