"""Agent 1 · 证据整理 Agent（组长王嘉铭兼）：只读原始订单与图片元数据，写结构化证据包，不改订单状态。"""

from __future__ import annotations

from typing import Any, Dict

from skills.evidence_packer import pack_return_evidence

EVIDENCE_CONTRACT_TEMPLATE: Dict[str, Any] = {
    "agent_id": "evidence_organizer",
    "owner": "王嘉铭（组长）",
    "goal": "将买家照片、订单、聊天记录与历史退货次数整理为可对账的结构化证据包，列出全部缺件。",
    "context": "原始退货申请单、照片元数据及客服聊天摘录。",
    "permissions": {
        "read": ["order_metadata", "photo_metadata", "chat_logs", "buyer_return_history"],
        "write": ["evidence_bundle"],
    },
    "expected_output": "包含 photo_ids、qc_signal、missing_items、high_risk_flags 与 status 的 JSON 证据包。",
    "acceptance_criteria": "证据编号可逐条对账，关键证据缺失明确列出且绝不静默跳过。",
    "failure_behavior": "关键证据缺失时返回 status='missing_evidence' 并标「待补件」，阻止进入裁决阶段。",
}


def run_evidence_agent(raw_case: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
    """执行 Agent 1（证据整理）：调用证据整理工具包输出可对账证据包。

    入参：
        raw_case: 原始退货申请字典。
        config: 系统配置字典。
    出参：
        包含 agent_id、status、evidence_bundle 与 decision_summary 的结果字典。
    失败时的行为：
        缺少关键订单或清晰照片时返回 status='missing_evidence'，由编排底座早停转「待补件」。
    """
    threshold = int(config.get("policy", {}).get("high_return_count_threshold", 3))
    # 权限边界硬约束：只读输入数据并生成只读副本，绝不修改或触碰任何订单状态接口
    bundle = pack_return_evidence(raw_case, high_return_threshold=threshold)
    summary = (
        f"证据齐备（照片编号：{', '.join(bundle['photo_ids']) or '无'}；质检信号：{bundle['qc_signal']}）"
        if bundle["status"] == "ready"
        else f"关键证据缺失，标「待补件」：{'；'.join(bundle['missing_items'])}"
    )
    return {
        "agent_id": "evidence_organizer",
        "agent_name": "Agent 1 · 证据整理",
        "skill_used": "evidence_packer",
        "status": bundle["status"],
        "evidence_bundle": bundle,
        "decision_summary": summary,
    }
