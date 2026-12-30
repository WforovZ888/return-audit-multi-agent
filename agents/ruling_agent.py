"""Agent 2 · 裁决出稿 Agent（成员 A 余鹏飞）：按政策条款产出裁决建议草稿，严禁触碰退款接口。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.llm import call_chat_completion
from skills.ruling_drafter import draft_ruling_by_rules

RULING_CONTRACT_TEMPLATE: Dict[str, Any] = {
    "agent_id": "ruling_drafter",
    "owner": "余鹏飞（成员 A）",
    "goal": "依据结构化证据包与版本化退货政策，给出「建议同意 / 建议拒绝 / 建议补件 / 转人工终审」裁决草稿及条款依据。",
    "context": "Agent 1 证据包、Agent 4 条款与时效结论。",
    "permissions": {
        "read": ["evidence_bundle", "timeline_assessment"],
        "write": ["ruling_draft"],
    },
    "expected_output": "含 recommendation、policy_version、cited_clauses、reasoning 与 draft_text 的裁决草稿。",
    "acceptance_criteria": "每条建议明确指向具体政策条款，严禁出现越权自动退款表述。",
    "failure_behavior": "政策匹配不上或证据模糊时输出「转人工终审」，绝不硬给同意或拒绝。",
}


def run_ruling_agent(
    evidence_bundle: Dict[str, Any],
    timeline_result: Dict[str, Any],
    config: Dict[str, Any],
    override_llm: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """执行 Agent 2（裁决出稿）：先由确定性工具包生成基线裁决，再按需调用大模型润色建议稿。

    入参：
        evidence_bundle: Agent 1 证据包。
        timeline_result: Agent 4 时效与版本结论。
        config: 系统配置字典。
        override_llm: 可选请求级大模型配置覆盖。
    出参：
        包含 agent_id、status、draft（含 reasoning，供日志归档但对复核方隔离）与 llm_meta 的字典。
    失败时的行为：
        外部模型未配置或超时时自动保留规则基线草稿并标明 degraded=True；绝不调用任何退款接口。
    """
    baseline = draft_ruling_by_rules(evidence_bundle, timeline_result)

    # 仅在配置启用 LLM 时用模型润色建议文案，核心结论与政策条款仍由确定性规则锚定防幻觉
    system_prompt = (
        "你是电商退货质检裁决出稿助手。必须严格遵守以下治理红线：\n"
        "1. 只能基于提供的【证据照片编号】和【政策条款】润色 120 字以内的中文建议草稿。\n"
        "2. 绝不能修改裁决结论方向，绝不能捏造不存在的照片编号，绝不能写“已为您退款/已自动退款/无需人工确认”。\n"
        "3. 必须在末尾强调最终决定须由人工终审员确认。"
    )
    user_prompt = (
        f"【订单与时效】订单 {evidence_bundle['order']['order_id']}，适用版本 {baseline['policy_version']}，"
        f"距购买日 {timeline_result.get('days_since_purchase')} 天，运费责任 {baseline['shipping_liability']}。\n"
        f"【证据照片】{evidence_bundle.get('photo_ids', [])}；质检信号：{evidence_bundle.get('qc_signal')}。\n"
        f"【基线裁决结论】{baseline['recommendation']}；引用条款：{baseline['cited_clauses']}。\n"
        f"【基线草稿】{baseline['draft_text']}"
    )
    llm_res = call_chat_completion(
        config=config,
        agent_name="ruling_drafter",
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        override_llm=override_llm,
    )

    draft = dict(baseline)
    if llm_res["used_real_llm"] and llm_res["content"]:
        draft["draft_text"] = llm_res["content"]

    return {
        "agent_id": "ruling_drafter",
        "agent_name": "Agent 2 · 裁决出稿",
        "skill_used": "ruling_drafter",
        "status": "drafted",
        "draft": draft,
        "llm_meta": {
            "used_real_llm": bool(llm_res["used_real_llm"]),
            "degraded": not bool(llm_res["used_real_llm"]),
            "provider": llm_res["provider"],
            "model": llm_res["model"],
            "request_id": llm_res["request_id"],
            "latency_ms": llm_res["latency_ms"],
            "reason": llm_res["reason"],
        },
        "decision_summary": f"出稿结论：{draft['recommendation']}（条款：{', '.join(draft['cited_clauses'])}）",
    }
