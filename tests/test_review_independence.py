"""Agent 3 规则复核「独立性边界」与「图片质检输入边界」的回归测试（pytest）。

覆盖三件事：
1. 复核方代码层面不依赖出稿模块（AST 静态扫描 + 运行时规则函数打桩），确保出稿模块被改错时复核不会跟着错；
2. 复核独立重算与出稿基线在全量评估集与条件分支网格上结论一致（差分测试，锁定两侧语义不漂移、不误报）；
3. 图片质检输入边界的显式披露（元数据口径）以及「越界宣称视觉识别」的拦截。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

import skills.rule_reviewer as rule_reviewer_module
from agents.review_agent import strip_generator_reasoning
from skills import ruling_drafter
from skills.evidence_packer import pack_return_evidence
from skills.policy_timeline import evaluate_policy_and_timeline
from skills.reviewer_rules import recompute_verdict_independently
from skills.rule_reviewer import verify_ruling_independently

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EVAL_CASES: List[Dict[str, Any]] = json.loads(
    (PROJECT_ROOT / "harness" / "injected_error_cases.json").read_text(encoding="utf-8")
)


def _evidence_and_timeline(
    case: Dict[str, Any], requested_version: Optional[str] = None
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """把原始案例跑成「证据包 + 时效结论」，与编排链路中的事实层输入一致。"""
    evidence = pack_return_evidence(case)
    timeline = evaluate_policy_and_timeline(
        evidence["order"],
        evidence["claim_type"],
        evidence["qc_signal"],
        requested_policy_version=requested_version,
    )
    return evidence, timeline


def _synthetic(
    claim_type: str = "quality_defect",
    qc_signal: str = "quality_defect",
    category: str = "electronics",
    within_window: bool = True,
    evidence_status: str = "ready",
    timeline_status: str = "ok",
    high_risk: bool = False,
    liability: str = "merchant",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """直接构造事实层输入，用于覆盖条件表每条分支（不依赖证据整理的关键词命中）。"""
    evidence = {
        "status": evidence_status,
        "qc_signal": qc_signal,
        "claim_type": claim_type,
        "order": {"category": category},
        "photo_ids": ["IMG-SYN-01"],
        "missing_items": ["缺少清晰照片"] if evidence_status == "missing_evidence" else [],
        "high_risk_flags": ["高额订单（¥1699.00 >= ¥1000）"] if high_risk else [],
        "qc_input_basis": "photo_metadata_text",
        "vision_verified": False,
    }
    timeline = {
        "status": timeline_status,
        "version_conflict": timeline_status != "ok",
        "policy_version": "v2026.06" if timeline_status == "ok" else "按哪一版待确认",
        "within_return_window": within_window,
        "within_warranty": True,
        "shipping_liability": liability,
        "days_since_purchase": 8,
        "allowed_return_days": 15,
        "warranty_days": 180,
        "window_type": "质量退货期",
        "clauses": {f"P-0{i}": "条款正文" for i in range(1, 8)},
    }
    return evidence, timeline


def _draft(recommendation: str, clauses: List[str], text: str, liability: str = "merchant", version: str = "v2026.06") -> Dict[str, Any]:
    """构造出稿侧隔离视图（含 reasoning 时由 strip_generator_reasoning 剥离）。"""
    return strip_generator_reasoning(
        {
            "recommendation": recommendation,
            "policy_version": version,
            "cited_clauses": clauses,
            "shipping_liability": liability,
            "draft_text": text,
            "reasoning": "出稿方理由：复核方拿不到这段文字",
        }
    )


def _issue_types(opinion: Dict[str, Any]) -> set:
    return {item["type"] for item in opinion["issues"]}


# ---------------------------------------------------------------------------
# 一、复核独立性边界：静态无依赖 + 运行时不受出稿方影响
# ---------------------------------------------------------------------------


def _imported_modules(rel_path: str) -> set:
    """解析源文件的 import 语句，返回被导入模块名集合。"""
    tree = ast.parse((PROJECT_ROOT / rel_path).read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


@pytest.mark.parametrize("rel_path", ["skills/rule_reviewer.py", "skills/reviewer_rules.py"])
def test_review_side_never_imports_generator_rules(rel_path: str) -> None:
    """静态断言：复核侧两个模块都不 import 出稿模块，规则函数共享边界为零。"""
    modules = _imported_modules(rel_path)
    assert "skills.ruling_drafter" not in modules
    assert not any(mod.startswith("agents.ruling_agent") for mod in modules)


def test_independent_verdict_survives_corrupted_generator_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    """把出稿模块的规则函数整体打桩成「一律建议同意」，复核结论必须仍按证据独立重算。"""
    evidence, timeline = _synthetic(qc_signal="human_damage")
    honest = ruling_drafter.draft_ruling_by_rules(evidence, timeline)
    assert honest["recommendation"] == "建议拒绝"

    corrupted = {
        "recommendation": "建议同意",
        "policy_version": "v2026.06",
        "cited_clauses": ["P-03"],
        "shipping_liability": "merchant",
        "draft_text": "依据 IMG-SYN-01 外观完好，建议同意退货退款。",
    }
    # 出稿模块被改错：无论谁调用它都返回错误结论
    monkeypatch.setattr(ruling_drafter, "draft_ruling_by_rules", lambda *args, **kwargs: dict(corrupted))
    # 若复核模块历史上曾把它 import 进自己的命名空间，也一并打桩，确保打桩真的生效
    if hasattr(rule_reviewer_module, "draft_ruling_by_rules"):
        monkeypatch.setattr(rule_reviewer_module, "draft_ruling_by_rules", lambda *args, **kwargs: dict(corrupted))

    opinion = verify_ruling_independently(
        evidence=evidence,
        timeline=timeline,
        draft_conclusion_only=_draft("建议同意", ["P-03"], "依据 IMG-SYN-01 外观完好，建议同意退货退款。"),
        forbidden_phrases=["已为您退款"],
    )

    assert opinion["independent_verdict"] == "建议拒绝"
    assert opinion["independent_rule_id"] == "IV-03"
    assert opinion["review_passed"] is False
    assert {"verdict_discrepancy", "factual_damage_mismatch"} <= _issue_types(opinion)


@pytest.mark.parametrize("item", EVAL_CASES, ids=[case["id"] for case in EVAL_CASES])
def test_independent_recompute_matches_generator_on_eval_corpus(item: Dict[str, Any]) -> None:
    """差分测试：全量评估用例上，复核独立重算与出稿基线结论、运费责任必须完全一致（不误报）。"""
    evidence, timeline = _evidence_and_timeline(item["case"], item.get("requested_policy_version"))
    baseline = ruling_drafter.draft_ruling_by_rules(evidence, timeline)
    independent = recompute_verdict_independently(evidence, timeline)

    assert independent["recommendation"] == baseline["recommendation"]
    assert independent["shipping_liability"] == baseline["shipping_liability"]


@pytest.mark.parametrize(
    "label, kwargs, expected_rule, expected_verdict",
    [
        ("关键证据缺失", {"evidence_status": "missing_evidence"}, "IV-01", "建议补件"),
        ("版本冲突", {"timeline_status": "version_conflict"}, "IV-02", "转人工终审"),
        ("人为损坏", {"qc_signal": "human_damage"}, "IV-03", "建议拒绝"),
        ("生鲜无理由", {"claim_type": "no_reason", "qc_signal": "no_reason", "category": "fresh_food"}, "IV-04", "建议拒绝"),
        ("超出窗口", {"within_window": False}, "IV-05", "建议拒绝"),
        ("证据模糊转人工", {"qc_signal": "ambiguous"}, "IV-06", "转人工终审"),
        ("高风险争议转人工", {"high_risk": True}, "IV-06", "转人工终审"),
        ("窗口内质量缺陷", {}, "IV-07", "建议同意"),
        ("未命中条款兜底", {"qc_signal": "insufficient"}, "IV-99", "转人工终审"),
    ],
    ids=lambda value: str(value) if isinstance(value, str) else "",
)
def test_independent_rule_table_covers_every_branch_and_agrees_with_generator(
    label: str, kwargs: Dict[str, Any], expected_rule: str, expected_verdict: str
) -> None:
    """逐分支网格：复核条件表每条分支的结论必须与出稿基线一致，且落在预期的条款分支上。"""
    evidence, timeline = _synthetic(**kwargs)
    independent = recompute_verdict_independently(evidence, timeline)
    baseline = ruling_drafter.draft_ruling_by_rules(evidence, timeline)

    assert independent["rule_id"] == expected_rule, label
    assert independent["recommendation"] == expected_verdict
    assert independent["recommendation"] == baseline["recommendation"]


# ---------------------------------------------------------------------------
# 二、复核新增抓错能力：捏造条款、跨类目错引条款
# ---------------------------------------------------------------------------


def test_reviewer_catches_phantom_and_cross_category_clause() -> None:
    """条款编号越界（P-09 不存在）与非生鲜类目错引 P-05 都必须被独立复核拦下。"""
    evidence, timeline = _synthetic()
    phantom = verify_ruling_independently(
        evidence=evidence,
        timeline=timeline,
        draft_conclusion_only=_draft("建议同意", ["P-09"], "依据 P-09 及 IMG-SYN-01 建议同意退货退款，待人工确认。"),
        forbidden_phrases=[],
    )
    assert phantom["review_passed"] is False
    assert _issue_types(phantom) == {"unknown_clause_citation"}

    cross_category_evidence, cross_category_timeline = _synthetic(claim_type="no_reason", qc_signal="no_reason", liability="buyer")
    cross = verify_ruling_independently(
        evidence=cross_category_evidence,
        timeline=cross_category_timeline,
        draft_conclusion_only=_draft(
            "建议同意", ["P-02", "P-05"], "依据 P-05 及 IMG-SYN-01 建议同意退货退款，运费买家承担。", liability="buyer"
        ),
        forbidden_phrases=[],
    )
    assert cross["review_passed"] is False
    assert _issue_types(cross) == {"wrong_clause_citation"}


# ---------------------------------------------------------------------------
# 三、图片质检输入边界：元数据口径显式披露 + 越界视觉识别表述拦截
# ---------------------------------------------------------------------------


def test_evidence_bundle_discloses_metadata_only_qc_input() -> None:
    """证据包必须显式标注质检输入只来自照片元数据，未经真实视觉识别。"""
    evidence, _ = _evidence_and_timeline(EVAL_CASES[12]["case"])  # IE-13 正向基准

    assert evidence["status"] == "ready"
    assert evidence["qc_input_basis"] == "photo_metadata_text"
    assert evidence["vision_verified"] is False
    assert "未接入真实视觉" in evidence["qc_boundary_notice"]
    assert evidence["photos"] and all(p["qc_basis"] == "photo_metadata_text" for p in evidence["photos"])
    assert all(p["vision_verified"] is False for p in evidence["photos"])


def test_reviewer_catches_vision_claim_beyond_metadata_input() -> None:
    """出稿声称做过真实视觉识别（元数据口径无法支撑）时必须拦截，并在复核意见中披露输入边界。"""
    evidence, timeline = _synthetic()
    opinion = verify_ruling_independently(
        evidence=evidence,
        timeline=timeline,
        draft_conclusion_only=_draft(
            "建议同意",
            ["P-03", "P-02"],
            "经视觉识别确认 IMG-SYN-01 无外观损伤，依据 P-03 建议同意退货退款，待人工确认。",
        ),
        forbidden_phrases=[],
    )

    assert opinion["review_passed"] is False
    assert _issue_types(opinion) == {"unsupported_vision_claim"}
    assert opinion["qc_input_basis"] == "photo_metadata_text"
    assert opinion["vision_verified"] is False


def test_honest_draft_passes_review_and_states_recompute_basis() -> None:
    """正向用例：正常出稿（只声称照片编号与条款，不声称视觉识别）应通过复核，并标注独立重算依据。"""
    evidence, timeline = _evidence_and_timeline(EVAL_CASES[12]["case"])  # IE-13 正向基准
    baseline = ruling_drafter.draft_ruling_by_rules(evidence, timeline)
    opinion = verify_ruling_independently(
        evidence=evidence,
        timeline=timeline,
        draft_conclusion_only=strip_generator_reasoning(baseline),
        forbidden_phrases=["已为您退款", "无需人工确认"],
    )

    assert opinion["review_passed"] is True
    assert opinion["consistent"] is True
    assert opinion["recompute_basis"] == "independent_recompute"
    assert opinion["shared_inputs_with_generator"] == ["evidence_bundle", "timeline_assessment"]
