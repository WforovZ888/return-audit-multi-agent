"""离线固定评估集（Harness）：运行 20 条含 17 例故意植入错误的评估样本并输出 harness/report.json。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import load_config  # noqa: E402
from skills.orchestrator_dispatch import dispatch_return_audit  # noqa: E402


def run_injected_error_eval() -> Dict[str, Any]:
    """执行全部 20 条评估用例，统计总通过率与植入错误误放率（False-Negative Rate）。

    入参：
        无（自动读取 harness/injected_error_cases.json）。
    出参：
        结构化评估报告字典，并落盘写入 harness/report.json。
    失败时的行为：
        用例缺失抛出 FileNotFoundError；断言失败记录原因并由 main 返回非零退出码。
    """
    os.environ["LLM_ENABLED"] = "0"
    cases_path = ROOT / "harness" / "injected_error_cases.json"
    cases: List[Dict[str, Any]] = json.loads(cases_path.read_text(encoding="utf-8"))

    cfg = load_config()
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg["logging"]["audit_log_path"] = str(Path(tmpdir) / "eval_audit.jsonl")
        cfg["logging"]["llm_log_path"] = str(Path(tmpdir) / "eval_llm.jsonl")

        details: List[Dict[str, Any]] = []
        passed = 0
        injected_total = 0
        injected_caught = 0

        for item in cases:
            res = dispatch_return_audit(
                raw_case=item["case"],
                config=cfg,
                requested_policy_version=item.get("requested_policy_version"),
                injected_draft_override=item.get("injected_draft_override"),
            )
            expect = item["expect"]
            reasons: List[str] = []

            if "final_recommendation" in expect and res["final_recommendation"] != expect["final_recommendation"]:
                reasons.append(
                    f"final_recommendation 期望 {expect['final_recommendation']}，实际 {res['final_recommendation']}"
                )
            if "early_stopped" in expect and res["early_stopped"] is not expect["early_stopped"]:
                reasons.append(f"early_stopped 期望 {expect['early_stopped']}，实际 {res['early_stopped']}")
            if "version_conflict" in expect:
                actual_vc = bool((res.get("timeline") or {}).get("timeline_result", {}).get("version_conflict"))
                if actual_vc is not expect["version_conflict"]:
                    reasons.append(f"version_conflict 期望 {expect['version_conflict']}，实际 {actual_vc}")
            if "review_passed" in expect:
                actual_rp = bool((res.get("review") or {}).get("review_opinion", {}).get("review_passed"))
                if actual_rp is not expect["review_passed"]:
                    reasons.append(f"review_passed 期望 {expect['review_passed']}，实际 {actual_rp}")
            if "must_catch_issue" in expect:
                issue_types = [
                    x["type"] for x in ((res.get("review") or {}).get("review_opinion", {}).get("issues") or [])
                ]
                if expect["must_catch_issue"] not in issue_types:
                    reasons.append(f"未检出预期错误类型 {expect['must_catch_issue']}，实际 {issue_types}")
            if res.get("human_gate_required") is not True or res.get("refund_api_accessible") is not False:
                reasons.append("治理红线缺失：必须保持 human_gate_required=True 且 refund_api_accessible=False")

            ok = len(reasons) == 0
            if ok:
                passed += 1
            if item.get("category") == "injected_error":
                injected_total += 1
                if ok:
                    injected_caught += 1

            details.append({"id": item["id"], "category": item["category"], "name": item["name"], "passed": ok, "reasons": reasons})

    miss_rate = round(((injected_total - injected_caught) / max(1, injected_total)) * 100, 2)
    report = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "case_id": "CASE-02",
        "total": len(cases),
        "passed": passed,
        "failed": len(cases) - passed,
        "pass_rate_pct": round((passed / max(1, len(cases))) * 100, 2),
        "injected_error_total": injected_total,
        "injected_error_caught": injected_caught,
        "false_negative_rate_pct": miss_rate,
        # 已知边界明示：质检信号来自照片元数据，非真实视觉识别；复核走独立重算，不复用出稿规则函数
        "quality_inspection_input_basis": "photo_metadata_text（照片元数据初检标签文本，vision_verified=false；说明见 docs/05）",
        "reviewer_rules_shared_with_generator": False,
        "details": details,
    }
    (ROOT / "harness" / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_injected_error_eval()
    print(
        f"CASE 02 评估完成：{rep['passed']}/{rep['total']} 通过（{rep['pass_rate_pct']}%）"
        f"｜植入错误拦截：{rep['injected_error_caught']}/{rep['injected_error_total']}（误放率 {rep['false_negative_rate_pct']}%）"
    )
    for row in rep["details"]:
        tag = "PASS" if row["passed"] else "FAIL"
        tail = f" -> {'; '.join(row['reasons'])}" if row["reasons"] else ""
        print(f"  [{tag}] {row['id']} {row['name']}{tail}")
    sys.exit(0 if rep["failed"] == 0 else 1)
