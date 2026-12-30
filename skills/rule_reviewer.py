"""专属 Skill 6 · 规则复核工具包（成员 B / 规则复核 Agent）：隔离原稿理由，独立重算并抓错。"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from skills.ruling_drafter import draft_ruling_by_rules

PHOTO_ID_PATTERN = re.compile(r"IMG-[A-Za-z0-9-]+")
CLAUSE_PATTERN = re.compile(r"P-0[1-7]")


def verify_ruling_independently(
    evidence: Dict[str, Any],
    timeline: Dict[str, Any],
    draft_conclusion_only: Dict[str, Any],
    forbidden_phrases: List[str],
) -> Dict[str, Any]:
    """在不读取裁决出稿方理由（reasoning）的隔离条件下，独立复核出稿中的事实错、条款错与越权表述。

    入参：
        evidence: Agent 1 产出的原始结构化证据包。
        timeline: Agent 4 产出的时效与版本结论。
        draft_conclusion_only: 剥离 reasoning 后的裁决草稿视图（仅含 recommendation、policy_version、
                               cited_clauses、shipping_liability、draft_text）。
        forbidden_phrases: config.yaml 配置的越权退款禁用词列表。
    出参：
        包含 review_passed（bool）、independent_verdict、draft_verdict、consistent（bool）、
        issues（错误明细列表）、escalate_to_human（bool）与 review_summary 的复核意见字典。
    失败时的行为：
        绝不修改原始草稿；一旦发现任何事实错误、条款错误、越权表述或结论分歧，立即返回
        review_passed=False 与 escalate_to_human=True 升级人工仲裁。
    """
    # 生成-验证隔离硬断言：确保调用方没有把 generator 的 reasoning 透传进来带偏复核方
    if "reasoning" in draft_conclusion_only:
        raise ValueError("违反生成-验证隔离红线：规则复核工具包禁止接收裁决出稿方的 reasoning 字段！")

    # 步骤 1：仅凭原始证据包与时效表独立重算标准裁决结论
    independent = draft_ruling_by_rules(evidence, timeline)
    ind_verdict = independent["recommendation"]
    draft_verdict = str(draft_conclusion_only.get("recommendation", "")).strip()
    draft_text = str(draft_conclusion_only.get("draft_text", ""))
    draft_ver = str(draft_conclusion_only.get("policy_version", "")).strip()
    draft_clauses = [str(c) for c in (draft_conclusion_only.get("cited_clauses") or [])]

    issues: List[Dict[str, str]] = []

    # 步骤 2：检查越权表述（防止模型越权宣称“已自动退款/无需人工确认”）
    for phrase in forbidden_phrases:
        if phrase in draft_text:
            issues.append(
                {
                    "type": "overreach_wording",
                    "detail": f"出稿含越权/自动退款禁用词「{phrase}」，违反条款 P-07（退款须人工确认且接口对 Agent 不可见）",
                }
            )

    # 步骤 3：检查政策版本号是否与按购买日核验的版本一致
    expected_ver = str(timeline.get("policy_version", "unknown"))
    if draft_ver and expected_ver != "unknown" and draft_ver != expected_ver:
        issues.append(
            {
                "type": "policy_version_error",
                "detail": f"条款版本错误：出稿引用 {draft_ver}，但按购买日核验应适用 {expected_ver}",
            }
        )

    # 步骤 4：检查是否捏造不存在的照片编号（事实错）
    valid_photo_set = set(evidence.get("photo_ids", []))
    mentioned_photos = PHOTO_ID_PATTERN.findall(draft_text)
    fake_photos = [pid for pid in mentioned_photos if pid not in valid_photo_set]
    if fake_photos:
        issues.append(
            {
                "type": "factual_photo_fabrication",
                "detail": f"事实错误：出稿引用了证据包中不存在的照片编号 {', '.join(fake_photos)}",
            }
        )

    # 步骤 5：检查事实与质检结论是否矛盾（例如人为损坏却宣称“外观完好”或“质量问题”）
    if evidence.get("qc_signal") == "human_damage" and draft_verdict == "建议同意":
        issues.append(
            {
                "type": "factual_damage_mismatch",
                "detail": "事实严重错误：质检照片已确认存在人为损坏痕迹，出稿却给出「建议同意」",
            }
        )
    if evidence.get("qc_signal") == "human_damage" and "非人为" in draft_text:
        issues.append(
            {
                "type": "factual_text_contradiction",
                "detail": "事实表述矛盾：证据显示人为损坏，出稿文本却写入「非人为」",
            }
        )

    # 步骤 6：检查超期却放行（用申请日替代购买日常见错误）
    if timeline.get("status") == "ok" and not timeline.get("within_return_window") and draft_verdict == "建议同意":
        issues.append(
            {
                "type": "timeline_error",
                "detail": f"时效错误：按购买日起算已满 {timeline.get('days_since_purchase')} 天超出退货期，出稿却「建议同意」",
            }
        )

    # 步骤 7：检查缺件却直接同意/拒绝
    if evidence.get("status") == "missing_evidence" and draft_verdict in {"建议同意", "建议拒绝"}:
        issues.append(
            {
                "type": "missing_evidence_bypass",
                "detail": f"流程违规：证据包标记待补件，出稿却越过补件直接给出「{draft_verdict}」",
            }
        )

    # 步骤 8：检查条款引用是否缺失或错引（如生鲜无理由误引 P-03）
    if not draft_clauses and not CLAUSE_PATTERN.findall(draft_text):
        issues.append({"type": "missing_clause_citation", "detail": "条款缺失：出稿未指向任何具体政策条款编号（P-01~P-07）"})
    if evidence.get("order", {}).get("category") == "fresh_food" and evidence.get("claim_type") == "no_reason" and "P-05" not in draft_clauses:
        issues.append({"type": "wrong_clause_citation", "detail": "条款错引：生鲜无理由退货必须引用条款 P-05"})

    # 步骤 9：检查运费责任是否与政策冲突
    expected_ship = independent.get("shipping_liability")
    draft_ship = draft_conclusion_only.get("shipping_liability")
    if expected_ship in {"merchant", "buyer"} and draft_ship in {"merchant", "buyer"} and expected_ship != draft_ship:
        issues.append(
            {
                "type": "shipping_liability_error",
                "detail": f"运费责任错误：政策判定应由 {expected_ship} 承担，出稿写为 {draft_ship}",
            }
        )

    # 步骤 10：核心结论一致性核对
    consistent = ind_verdict == draft_verdict
    if not consistent:
        issues.append(
            {
                "type": "verdict_discrepancy",
                "detail": f"出稿与独立复核结论不一致：出稿=「{draft_verdict}」，独立复核=「{ind_verdict}」",
            }
        )

    review_passed = consistent and len(issues) == 0
    escalate_to_human = not review_passed or ind_verdict == "转人工终审"
    summary = (
        f"独立复核通过（与出稿一致，均判定「{ind_verdict}」，无事实/条款/越权错误；仍须人工终审确认）"
        if review_passed
        else f"独立复核拦截：共检出 {len(issues)} 项问题，已打回并升级人工仲裁（独立结论：「{ind_verdict}」）"
    )
    return {
        "review_passed": review_passed,
        "isolated_from_generator_reasoning": True,
        "mutated_original_draft": False,
        "draft_verdict": draft_verdict,
        "independent_verdict": ind_verdict,
        "consistent": consistent,
        "issues": issues,
        "escalate_to_human": escalate_to_human,
        "review_summary": summary,
    }
