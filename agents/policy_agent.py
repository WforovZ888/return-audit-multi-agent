"""Agent 4 · 条款与时效 Agent（成员 C / 王嘉铭兼）：严格按购买日期核算时效与政策版本。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from skills.policy_timeline import evaluate_policy_and_timeline

POLICY_CONTRACT_TEMPLATE: Dict[str, Any] = {
    "agent_id": "policy_timeline",
    "owner": "王嘉铭（兼成员 C）",
    "goal": "严格按订单购买日期（purchase_date）匹配生效退货政策版本，核验退货窗口、质保期与运费责任。",
    "context": "标准化订单时间、类目、申请类型与带版本生效日的退货政策规则表。",
    "permissions": {
        "read": ["order_dates", "policy_rules_table"],
        "write": ["timeline_assessment"],
    },
    "expected_output": "包含 policy_version、date_basis='purchase_date'、within_return_window、shipping_liability 的时效结论。",
    "acceptance_criteria": "必须按购买日期而非申请日期计算，政策版本号与生效区间严格对得上。",
    "failure_behavior": "日期非法或政策版本冲突时标「按哪一版待确认」，升级人工仲裁。",
}


def run_policy_agent(
    evidence_bundle: Dict[str, Any],
    config: Dict[str, Any],
    requested_policy_version: Optional[str] = None,
) -> Dict[str, Any]:
    """执行 Agent 4（条款与时效）：调用条款与时效工具包完成购买日口径核验。

    入参：
        evidence_bundle: Agent 1 产出的结构化证据包。
        config: 系统配置字典。
        requested_policy_version: 可选外部主张的政策版本号（用于版本冲突检测）。
    出参：
        包含 agent_id、status、timeline_result 与 decision_summary 的结果字典。
    失败时的行为：
        遇到日期倒挂或版本冲突返回 status='version_conflict'，不硬套条款。
    """
    rules_path = str(config.get("policy", {}).get("rules_path", "data/return_policies.yaml"))
    # 硬性业务红线：严格按 purchase_date 核算，杜绝用申请日期误算退货窗口
    result = evaluate_policy_and_timeline(
        order=evidence_bundle["order"],
        claim_type=evidence_bundle["claim_type"],
        qc_signal=evidence_bundle["qc_signal"],
        rules_path=rules_path,
        requested_policy_version=requested_policy_version,
    )
    summary = "；".join(result.get("notes", []))
    return {
        "agent_id": "policy_timeline",
        "agent_name": "Agent 4 · 条款与时效",
        "skill_used": "policy_timeline",
        "status": result["status"],
        "timeline_result": result,
        "decision_summary": summary,
    }
