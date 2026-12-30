"""底座 Skill 1 · 编排调度器（组长王嘉铭开发）：按「生成验证」模式调度 4 个子 Agent、执行早停与双轨留痕。"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from agents.evidence_agent import EVIDENCE_CONTRACT_TEMPLATE, run_evidence_agent
from agents.policy_agent import POLICY_CONTRACT_TEMPLATE, run_policy_agent
from agents.review_agent import REVIEW_CONTRACT_TEMPLATE, run_review_agent, strip_generator_reasoning
from agents.ruling_agent import RULING_CONTRACT_TEMPLATE, run_ruling_agent
from skills.audit_logger import record_audit_entry
from skills.contract_validator import validate_delegation_contract


def build_execution_plan(case_id: str) -> Dict[str, Any]:
    """生成 CASE 02「生成—验证」编排执行计划。

    入参：
        case_id: 当前任务编号。
    出参：
        包含编排模式、4 阶段顺序、早停条件与隔离策略的执行计划字典。
    失败时的行为：
        不抛异常。
    """
    return {
        "case_id": case_id,
        "mode": "generator_verifier",
        "stages": [
            {"step": 1, "agent": "evidence_organizer", "early_stop_if": "missing_evidence -> 待补件"},
            {"step": 2, "agent": "policy_timeline", "early_stop_if": "version_conflict -> 按哪一版待确认"},
            {"step": 3, "agent": "ruling_drafter", "role": "generator"},
            {"step": 4, "agent": "rule_reviewer", "role": "verifier（隔离 reasoning，不改原稿）"},
        ],
        "human_gate": "任何同意/拒绝/补件结论均须人工终审确认；退款接口对全部 Agent 不可见。",
    }


def dispatch_return_audit(
    raw_case: Dict[str, Any],
    config: Dict[str, Any],
    override_llm: Optional[Dict[str, str]] = None,
    requested_policy_version: Optional[str] = None,
    injected_draft_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行退货质检与售后裁决全链路多智能体编排，并写入双轨审计日志。

    入参：
        raw_case: 原始退货申请字典。
        config: 系统配置字典。
        override_llm: 可选请求级大模型配置覆盖。
        requested_policy_version: 可选外部主张的政策版本号（用于测试版本冲突）。
        injected_draft_override: 仅用于评估集/红蓝演练注入故意错误的出稿，验证复核 Agent 抓错能力。
    出参：
        包含 trace_id、plan、contract_checks、agents 四阶段结果、final_recommendation、
        escalated_to_human、human_gate_required 与 audit_id 的完整编排响应。
    失败时的行为：
        任一委托契约校验不通过立即中止派活并抛 RuntimeError；
        关键证据缺失早停返「建议补件」；版本冲突或复核不一致升级「转人工终审」。
    """
    trace_id = f"trc-{uuid.uuid4().hex[:10]}"
    case_id = str(raw_case.get("case_id") or (raw_case.get("order") or {}).get("order_id") or trace_id)
    plan = build_execution_plan(case_id)
    contract_checks: List[Dict[str, Any]] = []
    agent_traces: List[Dict[str, Any]] = []

    def _verify_contract(template: Dict[str, Any]) -> None:
        check = validate_delegation_contract(template)
        contract_checks.append(check)
        if not check["valid"]:
            raise RuntimeError(f"委托契约校验未通过，禁止派活：{check['summary']}")

    # ===== 阶段 1：Agent 1 证据整理 =====
    _verify_contract(EVIDENCE_CONTRACT_TEMPLATE)
    ev_res = run_evidence_agent(raw_case, config)
    evidence = ev_res["evidence_bundle"]
    agent_traces.append({"agent": ev_res["agent_id"], "status": ev_res["status"], "summary": ev_res["decision_summary"]})

    # 早停红线 1：关键证据缺失且非错误注入评估时，直接标「待补件」不进入裁决
    if evidence["status"] == "missing_evidence" and injected_draft_override is None:
        final_rec = "建议补件"
        review_placeholder = {
            "review_passed": True,
            "skipped": True,
            "review_summary": "证据整理阶段已触发早停（待补件），未进入裁决与退款路径。",
            "issues": [],
            "escalate_to_human": False,
        }
        audit = record_audit_entry(
            config=config,
            trace_id=trace_id,
            case_id=case_id,
            order_id=evidence["order"]["order_id"],
            evidence_photo_ids=evidence["photo_ids"],
            policy_version="N/A（待补件早停）",
            rule_hits=["P-01"],
            draft_conclusion="建议补件",
            review_opinion=review_placeholder,
            final_recommendation=final_rec,
            agent_traces=agent_traces,
        )
        return {
            "trace_id": trace_id,
            "audit_id": audit["audit_id"],
            "case_id": case_id,
            "order_id": evidence["order"]["order_id"],
            "plan": plan,
            "early_stopped": True,
            "early_stop_reason": "关键证据缺失 → 标「待补件」，不进入裁决",
            "contract_checks": contract_checks,
            "evidence": ev_res,
            "timeline": None,
            "draft": None,
            "review": None,
            "final_recommendation": final_rec,
            "escalated_to_human": False,
            "human_gate_required": True,
            "refund_api_accessible": False,
            "human_gate_notice": "系统只输出建议草稿，真实退款接口对所有 Agent 完全不可见，须人工终审确认。",
        }

    # ===== 阶段 2：Agent 4 条款与时效（严格按购买日核算） =====
    _verify_contract(POLICY_CONTRACT_TEMPLATE)
    pol_res = run_policy_agent(evidence, config, requested_policy_version=requested_policy_version)
    timeline = pol_res["timeline_result"]
    agent_traces.append({"agent": pol_res["agent_id"], "status": pol_res["status"], "summary": pol_res["decision_summary"]})

    # ===== 阶段 3：Agent 2 裁决出稿（Generator） =====
    _verify_contract(RULING_CONTRACT_TEMPLATE)
    if injected_draft_override is not None:
        # 仅在评估集测试复核抓错能力时注入故意错误的出稿
        draft_obj = dict(injected_draft_override)
        rul_res = {
            "agent_id": "ruling_drafter",
            "agent_name": "Agent 2 · 裁决出稿（植入错误演练样本）",
            "skill_used": "ruling_drafter",
            "status": "injected_for_eval",
            "draft": draft_obj,
            "llm_meta": {"used_real_llm": False, "degraded": True, "reason": "EVAL_INJECTED_DRAFT"},
            "decision_summary": f"植入错误出稿：{draft_obj.get('recommendation', '')}",
        }
    else:
        rul_res = run_ruling_agent(evidence, timeline, config, override_llm=override_llm)
        draft_obj = rul_res["draft"]
    agent_traces.append({"agent": rul_res["agent_id"], "status": rul_res["status"], "summary": rul_res["decision_summary"]})

    # ===== 阶段 4：Agent 3 规则复核（Verifier，强制剥离 reasoning 隔离） =====
    _verify_contract(REVIEW_CONTRACT_TEMPLATE)
    isolated_view = strip_generator_reasoning(draft_obj)
    rev_res = run_review_agent(evidence, timeline, isolated_view, config)
    opinion = rev_res["review_opinion"]
    agent_traces.append({"agent": rev_res["agent_id"], "status": rev_res["status"], "summary": rev_res["decision_summary"]})

    # 汇合决策红线：复核不通过、版本冲突或任一方要求转人工，一律升级「转人工终审」
    if not opinion["review_passed"] or timeline.get("version_conflict") or opinion["escalate_to_human"]:
        final_rec = "转人工终审"
        escalated = True
    else:
        final_rec = str(draft_obj.get("recommendation", "转人工终审"))
        escalated = final_rec == "转人工终审"

    audit = record_audit_entry(
        config=config,
        trace_id=trace_id,
        case_id=case_id,
        order_id=evidence["order"]["order_id"],
        evidence_photo_ids=evidence["photo_ids"],
        policy_version=str(timeline.get("policy_version", "unknown")),
        rule_hits=list(draft_obj.get("cited_clauses") or []),
        draft_conclusion=str(draft_obj.get("recommendation", "")),
        review_opinion=opinion,
        final_recommendation=final_rec,
        agent_traces=agent_traces,
    )

    return {
        "trace_id": trace_id,
        "audit_id": audit["audit_id"],
        "case_id": case_id,
        "order_id": evidence["order"]["order_id"],
        "plan": plan,
        "early_stopped": False,
        "early_stop_reason": None,
        "contract_checks": contract_checks,
        "evidence": ev_res,
        "timeline": pol_res,
        "draft": rul_res,
        "review": rev_res,
        "final_recommendation": final_rec,
        "escalated_to_human": escalated,
        "human_gate_required": True,
        "refund_api_accessible": False,
        "human_gate_notice": "系统只输出退款建议草稿，真实退款接口对所有 Agent 完全不可见，最终决定必须由人工终审确认。",
    }
