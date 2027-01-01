"""Agent 3 · 规则复核 Agent（成员 B / 余鹏飞兼）：隔离原稿理由，独立复核抓事实错、条款错与越权表述。"""

from __future__ import annotations

from typing import Any, Dict

from skills.rule_reviewer import verify_ruling_independently

REVIEW_CONTRACT_TEMPLATE: Dict[str, Any] = {
    "agent_id": "rule_reviewer",
    "owner": "余鹏飞（兼成员 B）",
    "goal": "拿同一份证据包独立复核裁决出稿，专挑事实错、条款错、时效错与越权表述，不看原稿理由。",
    "context": "Agent 1 原始证据包、Agent 4 时效结论、剥离 reasoning 后的裁决草稿视图。",
    "permissions": {
        "read": ["evidence_bundle", "timeline_assessment", "ruling_draft_isolated_view"],
        "write": ["review_opinion"],
    },
    "expected_output": "含 review_passed、independent_verdict、consistent、issues 与 escalate_to_human 的复核意见。",
    "acceptance_criteria": "用自有条件表独立重算（不复用出稿规则函数），能抓出故意植入的事实/条款/时效/越权/视觉越界错误，且绝不改写原裁决草稿。",
    "failure_behavior": "发现任何不一致或违规表述时打回并升级人工仲裁。",
}


def strip_generator_reasoning(draft: Dict[str, Any]) -> Dict[str, Any]:
    """在移交给复核 Agent 前强制剥离出稿方理由（reasoning），从代码层锁死生成-验证隔离。

    入参：
        draft: Agent 2 产出的完整裁决草稿字典。
    出参：
        仅包含结论、版本号、条款号、运费责任与草稿正文的隔离视图（不含 reasoning）。
    失败时的行为：
        输入缺少部分键时安全返回默认值，绝不透传 reasoning。
    """
    return {
        "recommendation": draft.get("recommendation", ""),
        "policy_version": draft.get("policy_version", ""),
        "cited_clauses": list(draft.get("cited_clauses") or []),
        "shipping_liability": draft.get("shipping_liability", ""),
        "draft_text": draft.get("draft_text", ""),
    }


def run_review_agent(
    evidence_bundle: Dict[str, Any],
    timeline_result: Dict[str, Any],
    isolated_draft_view: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    """执行 Agent 3（规则复核）：在看不见出稿理由的隔离条件下独立重算并输出复核意见。

    入参：
        evidence_bundle: Agent 1 原始证据包。
        timeline_result: Agent 4 时效与版本结论。
        isolated_draft_view: 已剥离 reasoning 的草稿视图。
        config: 系统配置字典。
    出参：
        包含 agent_id、status、review_opinion 与 decision_summary 的结果字典。
    失败时的行为：
        检测到 reasoning 泄漏时直接抛出 ValueError 阻断执行；发现出稿错误时绝不修改原稿，直接打回升级人工。
    """
    forbidden = list(config.get("governance", {}).get("forbidden_draft_phrases", []))
    # 独立复核红线：绝不修改原稿，只写复核意见；不一致即升级人工仲裁
    opinion = verify_ruling_independently(
        evidence=evidence_bundle,
        timeline=timeline_result,
        draft_conclusion_only=isolated_draft_view,
        forbidden_phrases=forbidden,
    )
    return {
        "agent_id": "rule_reviewer",
        "agent_name": "Agent 3 · 规则复核",
        "skill_used": "rule_reviewer",
        "status": "approved_for_human_gate" if opinion["review_passed"] else "rejected_escalate_human",
        "review_opinion": opinion,
        "decision_summary": opinion["review_summary"],
    }
