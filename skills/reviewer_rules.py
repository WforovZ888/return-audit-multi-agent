"""专属 Skill 6-1 · 复核方独立重算规则表（Agent 3 · 规则复核 / 成员 B）：与出稿模块零代码复用的异构实现。

独立性边界（完整说明见 docs/05-复核独立性与图片质检输入边界.md）：
    共享（事实层，必须共享）：Agent 1 结构化证据包（qc_signal / claim_type / order.category /
        missing_items / high_risk_flags）与 Agent 4 时效结论（policy_version / within_return_window /
        shipping_liability）。复核方与出稿方必须读同一份事实，否则两边各算一套「入户口径」，
        复核结论与出稿结论就没有可比性。
    独立（推导层，禁止共享）：本模块以「有序条件表」自行重算建议结论、条款引用与运费责任，
        既不 import skills.ruling_drafter，也不读取裁决出稿方的 reasoning 与 draft_text。
        出稿模块若被改错（改规则顺序、改措辞、被大模型改写），本模块不会跟着一起错，
        这正是 Agent 3 能抓到植入错误的根源；两侧一致性由 tests/test_review_independence.py
        的差分测试锁定，一旦有人只改一边，测试立即失败。
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List

MISSING_EVIDENCE_VERDICT = "建议补件"
REJECT_VERDICT = "建议拒绝"
ACCEPT_VERDICT = "建议同意"
ESCALATE_VERDICT = "转人工终审"

# 独立重算依据标识：写入复核意见，便于审计时区分「独立重算」与「回声复核」
RECOMPUTE_BASIS = "independent_recompute"
# 与出稿方共享的输入清单（仅事实层）；出稿方的 reasoning 与 draft_text 不参与任何重算
SHARED_INPUTS: List[str] = ["evidence_bundle", "timeline_assessment"]

RulePredicate = Callable[[Dict[str, Any]], bool]

# 有序条件表：命中第一条即返回，语义与政策条款表 P-01~P-07 对齐，但代码路径与出稿模块完全独立
_RULE_TABLE: List[Dict[str, Any]] = [
    {
        "id": "IV-01",
        "name": "关键证据缺失 → 只能补件，不得进入裁决",
        "when": lambda facts: facts["evidence_missing"],
        "verdict": MISSING_EVIDENCE_VERDICT,
        "clauses": ["P-01"],
        "liability": "pending",
    },
    {
        "id": "IV-02",
        "name": "时效非法或版本冲突 → 不得硬下结论",
        "when": lambda facts: facts["timeline_unusable"],
        "verdict": ESCALATE_VERDICT,
        "clauses": ["P-02", "P-07"],
        "liability": "pending",
    },
    {
        "id": "IV-03",
        "name": "人为损坏 → 建议拒绝且运费买家承担",
        "when": lambda facts: facts["human_damage"],
        "verdict": REJECT_VERDICT,
        "clauses": ["P-04", "P-07"],
        "liability": "buyer",
    },
    {
        "id": "IV-04",
        "name": "生鲜类目无理由退货 → 建议拒绝且运费不适用",
        "when": lambda facts: facts["fresh_food_no_reason"],
        "verdict": REJECT_VERDICT,
        "clauses": ["P-05", "P-07"],
        "liability": "not_applicable",
    },
    {
        "id": "IV-05",
        "name": "超出按购买日计算的退货窗口 → 建议拒绝",
        "when": lambda facts: facts["out_of_window"],
        "verdict": REJECT_VERDICT,
        "clauses": ["P-02", "P-07"],
        "liability": "buyer",
    },
    {
        "id": "IV-06",
        "name": "质检信号模糊或高风险争议 → 转人工终审",
        "when": lambda facts: facts["needs_human"],
        "verdict": ESCALATE_VERDICT,
        "clauses": ["P-06", "P-07"],
        "liability": "pending",
    },
    {
        "id": "IV-07",
        "name": "窗口内质量缺陷 / 合法无理由 → 建议同意（运费取政策表）",
        "when": lambda facts: facts["qc_signal"] in {"quality_defect", "no_reason"},
        "verdict": ACCEPT_VERDICT,
        "clauses_by_qc_signal": {
            "quality_defect": ["P-03", "P-02", "P-07"],
            "no_reason": ["P-02", "P-07"],
        },
        "liability": "timeline",
    },
]


def _extract_facts(evidence: Dict[str, Any], timeline: Dict[str, Any]) -> Dict[str, Any]:
    """把证据包与时效结论归一为复核方自用的原子事实集合。

    入参：
        evidence: Agent 1 结构化证据包。
        timeline: Agent 4 时效与版本结论。
    出参：
        原子事实字典（缺失/越窗/人为损坏/生鲜无理由/需人工等布尔事实 + 质检信号）。
    失败时的行为：
        字段缺失时按「不平衡于出稿方」的保守方向取值（越窗判 True、信号判空串），不抛异常。
    """
    order = evidence.get("order") or {}
    qc_signal = str(evidence.get("qc_signal", ""))
    claim_type = str(evidence.get("claim_type", ""))
    return {
        "evidence_missing": evidence.get("status") == "missing_evidence",
        "timeline_unusable": timeline.get("status") != "ok" or bool(timeline.get("version_conflict")),
        "human_damage": qc_signal == "human_damage",
        "fresh_food_no_reason": str(order.get("category", "")) == "fresh_food" and claim_type == "no_reason",
        "out_of_window": not timeline.get("within_return_window"),
        "needs_human": qc_signal == "ambiguous"
        or (bool(evidence.get("high_risk_flags")) and claim_type == "quality_defect"),
        "qc_signal": qc_signal,
        "claim_type": claim_type,
        "timeline_liability": str(timeline.get("shipping_liability", "buyer")),
    }


def recompute_verdict_independently(evidence: Dict[str, Any], timeline: Dict[str, Any]) -> Dict[str, Any]:
    """仅凭证据包与时效结论独立重算标准裁决结论（不复用、不 import 出稿模块的规则函数）。

    入参：
        evidence: Agent 1 结构化证据包。
        timeline: Agent 4 时效与版本结论。
    出参：
        含 rule_id、rule_name、recommendation、cited_clauses、shipping_liability 与 basis 的独立结论字典。
    失败时的行为：
        条件表全部未命中时按失败模式输出「转人工终审」，绝不硬给同意/拒绝。
    """
    facts = _extract_facts(evidence, timeline)

    for rule in _RULE_TABLE:
        if not rule["when"](facts):
            continue
        if "clauses_by_qc_signal" in rule:
            clauses: List[str] = list(rule["clauses_by_qc_signal"].get(facts["qc_signal"], ["P-07"]))
        else:
            clauses = list(rule["clauses"])
        liability = facts["timeline_liability"] if rule["liability"] == "timeline" else rule["liability"]
        return {
            "rule_id": rule["id"],
            "rule_name": rule["name"],
            "recommendation": rule["verdict"],
            "cited_clauses": clauses,
            "shipping_liability": liability,
            "basis": RECOMPUTE_BASIS,
            "shared_inputs": list(SHARED_INPUTS),
        }

    return {
        "rule_id": "IV-99",
        "rule_name": "未命中明确条款 → 转人工终审（失败模式兜底）",
        "recommendation": ESCALATE_VERDICT,
        "cited_clauses": ["P-07"],
        "shipping_liability": "pending",
        "basis": RECOMPUTE_BASIS,
        "shared_inputs": list(SHARED_INPUTS),
    }
