"""底座 Skill 2 · 委托契约校验器（组长开发）：派活前硬性校验六要素与治理红线。"""

from __future__ import annotations

from typing import Any, Dict, List

# 课程规范要求每张委托单必须写全的六项要素
REQUIRED_CONTRACT_FIELDS = (
    "goal",
    "context",
    "permissions",
    "expected_output",
    "acceptance_criteria",
    "failure_behavior",
)

# 治理红线：任何 Agent 严禁获得真实退款或改写订单状态的写权限
FORBIDDEN_PERMISSIONS = (
    "refund_api",
    "execute_refund",
    "write_order_status",
    "modify_order",
    "mutate_draft_in_verifier",
)


def validate_delegation_contract(contract: Dict[str, Any]) -> Dict[str, Any]:
    """校验编排底座向子 Agent 下发的委托契约单是否六要素齐全且不触碰治理红线。

    入参：
        contract: 委托单字典，包含 agent_id 及六要素（goal/context/permissions/
                  expected_output/acceptance_criteria/failure_behavior）。
    出参：
        结构化校验结果：{"valid": bool, "agent_id": str, "missing_fields": list,
                         "redline_violations": list, "summary": str}。
    失败时的行为：
        输入非字典或缺少字段时不抛异常，返回 valid=False 并逐项列出缺失与违规内容。
    """
    if not isinstance(contract, dict):
        return {
            "valid": False,
            "agent_id": "unknown",
            "missing_fields": list(REQUIRED_CONTRACT_FIELDS),
            "redline_violations": ["委托单不是合法字典结构"],
            "summary": "委托单格式非法，拒绝派活",
        }

    agent_id = str(contract.get("agent_id", "unknown")).strip() or "unknown"
    missing: List[str] = []
    for field in REQUIRED_CONTRACT_FIELDS:
        val = contract.get(field)
        if val is None or (isinstance(val, (str, list, dict)) and len(val) == 0):
            missing.append(field)

    violations: List[str] = []
    perms = contract.get("permissions", {})
    write_perms = perms.get("write", []) if isinstance(perms, dict) else []
    read_perms = perms.get("read", []) if isinstance(perms, dict) else []

    # 权限红线审查：真实退款接口对所有 Agent 不可见，严禁出现任何退款或改单权限
    for perm in list(write_perms) + list(read_perms):
        p_low = str(perm).lower()
        if any(bad in p_low for bad in FORBIDDEN_PERMISSIONS) or "refund" in p_low:
            violations.append(f"越权申请禁止权限：{perm}")

    # 生成—验证隔离红线审查：规则复核 Agent 绝不允许读取裁决出稿方的理由（generator_reasoning）
    if agent_id == "rule_reviewer":
        for rp in read_perms:
            if "reasoning" in str(rp).lower() or "rationale" in str(rp).lower():
                violations.append(f"破坏生成-验证隔离：复核 Agent 禁止读取 {rp}")
        for wp in write_perms:
            if "draft" in str(wp).lower() and "review" not in str(wp).lower():
                violations.append(f"越权修改原稿：复核 Agent 禁止写入 {wp}")

    valid = len(missing) == 0 and len(violations) == 0
    summary = (
        f"委托单校验通过（{agent_id}，六要素齐全且符合治理红线）"
        if valid
        else f"委托单校验失败（{agent_id}）：缺项={missing}，红线违规={violations}"
    )
    return {
        "valid": valid,
        "agent_id": agent_id,
        "missing_fields": missing,
        "redline_violations": violations,
        "summary": summary,
    }
