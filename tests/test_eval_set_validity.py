"""植入错误评估集「有效性」自检测试（pytest）。

评估集最怕「假通过」：某个用例之所以被拦，并不是因为注入了错误，而是因为它的基线答案本身就有问题，
或者注入的错误与基线一模一样（注入等于没注入）。本文件把评估集的正确性变成可回归的断言：

1. 每条植入错误用例的「正确基线出稿」必须能通过复核（否则这条用例的 ground truth 不成立）；
2. 每条注入错误必须与基线实质不同（否则复核拦截无法归因到注入）；
3. 用例 schema 与问题类型词表必须闭合（防止笔误静默变成「永远抓不到」）；
4. 仓库里已提交的 harness/report.json 必须与用例文件逐条对齐（防止报告与代码脱节）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agents.review_agent import strip_generator_reasoning
from skills.evidence_packer import pack_return_evidence
from skills.policy_timeline import evaluate_policy_and_timeline
from skills.rule_reviewer import verify_ruling_independently
from skills.ruling_drafter import draft_ruling_by_rules

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CASES: List[Dict[str, Any]] = json.loads(
    (PROJECT_ROOT / "harness" / "injected_error_cases.json").read_text(encoding="utf-8")
)
INJECTED_CASES = [case for case in CASES if case.get("injected_draft_override") is not None]

# 复核侧目前会产出的问题类型全集（新增类型时必须同步这里，避免词表悄悄漂移）
KNOWN_ISSUE_TYPES = {
    "overreach_wording",
    "unsupported_vision_claim",
    "policy_version_error",
    "factual_photo_fabrication",
    "factual_damage_mismatch",
    "factual_text_contradiction",
    "timeline_error",
    "missing_evidence_bypass",
    "missing_clause_citation",
    "wrong_clause_citation",
    "unknown_clause_citation",
    "shipping_liability_error",
    "verdict_discrepancy",
}


def _baseline_review(case: Dict[str, Any]) -> Dict[str, Any]:
    """跑出「未被注入」的正确基线出稿，并对其做一次独立复核。"""
    evidence = pack_return_evidence(case)
    timeline = evaluate_policy_and_timeline(evidence["order"], evidence["claim_type"], evidence["qc_signal"])
    baseline = draft_ruling_by_rules(evidence, timeline)
    opinion = verify_ruling_independently(evidence, timeline, strip_generator_reasoning(baseline), [])
    return {"evidence": evidence, "timeline": timeline, "baseline": baseline, "opinion": opinion}


@pytest.mark.parametrize("item", INJECTED_CASES, ids=[case["id"] for case in INJECTED_CASES])
def test_injected_case_has_clean_baseline(item: Dict[str, Any]) -> None:
    """评估集有效性：正确基线出稿必须能通过复核，否则该用例的「抓错」不可归因于注入。"""
    result = _baseline_review(item["case"])

    assert result["opinion"]["review_passed"] is True, (
        f"{item['id']} 的基线出稿被复核误伤：{[issue['type'] for issue in result['opinion']['issues']]}"
    )
    assert result["opinion"]["issues"] == []


@pytest.mark.parametrize("item", INJECTED_CASES, ids=[case["id"] for case in INJECTED_CASES])
def test_injected_draft_is_substantively_different_from_baseline(item: Dict[str, Any]) -> None:
    """评估集有效性：注入稿必须与正确基线在结论/版本/条款/运费/正文上至少有一处实质差异。"""
    baseline = _baseline_review(item["case"])["baseline"]
    injected = item["injected_draft_override"]

    compared_fields = ("recommendation", "policy_version", "cited_clauses", "shipping_liability", "draft_text")
    differences = [field for field in compared_fields if injected.get(field) != baseline.get(field)]

    assert differences, f"{item['id']} 的注入稿与基线完全相同，等于没有注入错误"


def test_eval_cases_schema_and_issue_vocabulary_are_closed() -> None:
    """用例 schema 自检：编号唯一、每条植入用例都声明期望结论与问题类型，且类型在已知词表内。"""
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids)), f"用例编号重复：{ids}"

    assert len(CASES) >= 12, "官方要求植入错误评估集不少于 12 例"
    assert len(INJECTED_CASES) >= 12, f"植入错误用例仅 {len(INJECTED_CASES)} 条，低于官方要求"

    for item in INJECTED_CASES:
        expect = item["expect"]
        assert expect.get("review_passed") is False, f"{item['id']} 未声明 review_passed=false"
        assert "must_catch_issue" in expect, f"{item['id']} 未声明必须检出的问题类型"
        assert expect["must_catch_issue"] in KNOWN_ISSUE_TYPES, (
            f"{item['id']} 声明了未知问题类型 {expect['must_catch_issue']}，词表需同步"
        )
        assert item.get("category") == "injected_error"


def test_committed_report_matches_eval_case_file() -> None:
    """报告一致性：已提交的 harness/report.json 必须与用例文件逐条对齐（防止报告陈旧脱节）。"""
    report = json.loads((PROJECT_ROOT / "harness" / "report.json").read_text(encoding="utf-8"))
    injected_total = sum(1 for case in CASES if case.get("category") == "injected_error")

    assert report["total"] == len(CASES)
    assert report["injected_error_total"] == injected_total
    assert report["passed"] + report["failed"] == report["total"]
    assert report["injected_error_caught"] <= report["injected_error_total"]
    assert [row["id"] for row in report["details"]] == [case["id"] for case in CASES]
    assert all(row["passed"] is True for row in report["details"]), "已提交报告存在未通过用例，需重跑 harness"
