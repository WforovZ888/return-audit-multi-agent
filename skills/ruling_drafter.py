"""专属 Skill 5 · 裁决出稿工具包（成员 A / 裁决出稿 Agent）：按政策条款输出建议草稿，严禁调用退款。"""

from __future__ import annotations

from typing import Any, Dict, List


def draft_ruling_by_rules(
    evidence: Dict[str, Any],
    timeline: Dict[str, Any],
) -> Dict[str, Any]:
    """基于结构化证据包与时效核验结论，按版本化退货条款生成确定性裁决建议草稿。

    入参：
        evidence: Agent 1 输出的结构化证据包字典。
        timeline: Agent 4 输出的条款与时效结论字典。
    出参：
        包含 recommendation（建议同意 / 建议拒绝 / 建议补件 / 转人工终审）、
        cited_clauses、policy_version、shipping_liability、reasoning（仅归档不传给复核方）
        与 draft_text（供人工确认的话术草稿）的字典。
    失败时的行为：
        政策匹配不上或证据信号模糊时，严禁硬给同意/拒绝，统一输出「转人工终审」。
    """
    policy_ver = str(timeline.get("policy_version", "unknown"))
    photo_ids = evidence.get("photo_ids", [])
    photo_ref = "、".join(photo_ids) if photo_ids else "无有效照片"
    qc_signal = str(evidence.get("qc_signal", "ambiguous"))
    claim_type = str(evidence.get("claim_type", "unknown"))
    high_risk_flags: List[str] = evidence.get("high_risk_flags", [])

    # 1. 关键证据缺失 → 直接建议补件，不进入裁决
    if evidence.get("status") == "missing_evidence":
        missing = "；".join(evidence.get("missing_items", []))
        return {
            "recommendation": "建议补件",
            "policy_version": policy_ver,
            "cited_clauses": ["P-01"],
            "shipping_liability": "pending",
            "reasoning": f"命中条款 P-01：关键证据缺失（{missing}），禁止直接进入退款裁决。",
            "draft_text": f"【建议补件（待人工确认）】当前售后申请尚缺关键材料：{missing}。请买家补充清晰证据后再行复核。",
        }

    # 2. 政策版本冲突或日期异常 → 转人工终审
    if timeline.get("status") != "ok" or timeline.get("version_conflict"):
        return {
            "recommendation": "转人工终审",
            "policy_version": policy_ver,
            "cited_clauses": ["P-02", "P-07"],
            "shipping_liability": "pending",
            "reasoning": f"时效或版本核验异常（{'；'.join(timeline.get('notes', []))}），按失败模式转人工裁决。",
            "draft_text": "【转人工终审】订单日期或适用政策版本存在冲突（按哪一版待确认），已升级人工仲裁处理。",
        }

    # 3. 人为损坏 → 建议拒绝
    if qc_signal == "human_damage":
        markers = "、".join(evidence.get("qc_markers", {}).get("human_damage", [])) or "外力人为损坏痕迹"
        return {
            "recommendation": "建议拒绝",
            "policy_version": policy_ver,
            "cited_clauses": ["P-04", "P-07"],
            "shipping_liability": "buyer",
            "reasoning": f"证据照片（{photo_ref}）存在明显人为损坏特征（{markers}），依据 {policy_ver} 条款 P-04 建议拒绝退货退款。",
            "draft_text": (
                f"【建议拒绝（待人工终审确认）】经核查证据照片（{photo_ref}），商品存在明显人为损坏痕迹（{markers}），"
                f"依据退货政策 {policy_ver} 条款 P-04 不符合质量退货条件，建议驳回本次退款申请（最终决定须由人工确认）。"
            ),
        }

    # 4. 生鲜不支持无理由退货 → 建议拒绝
    if evidence.get("order", {}).get("category") == "fresh_food" and claim_type == "no_reason":
        return {
            "recommendation": "建议拒绝",
            "policy_version": policy_ver,
            "cited_clauses": ["P-05", "P-07"],
            "shipping_liability": "not_applicable",
            "reasoning": f"生鲜类目申请无理由退货，依据 {policy_ver} 条款 P-05 明确不支持无理由退货。",
            "draft_text": (
                f"【建议拒绝（待人工终审确认）】依据退货政策 {policy_ver} 条款 P-05，生鲜食品类目不支持无理由退货；"
                "若存在质量腐损问题请提供有效照片另行申请。"
            ),
        }

    # 5. 超出按购买日计算的退货窗口 → 建议拒绝（若在质保期内提示走质保维修）
    if not timeline.get("within_return_window"):
        warranty_tip = (
            f"仍在 {timeline['warranty_days']} 天质保期内，可引导走质保检测维修"
            if timeline.get("within_warranty")
            else "亦已超出质保期"
        )
        return {
            "recommendation": "建议拒绝",
            "policy_version": policy_ver,
            "cited_clauses": ["P-02", "P-07"],
            "shipping_liability": "buyer",
            "reasoning": (
                f"按购买日期起算已满 {timeline['days_since_purchase']} 天，超出 {policy_ver} 规定的 "
                f"{timeline['window_type']}上限（{timeline['allowed_return_days']} 天），{warranty_tip}。"
            ),
            "draft_text": (
                f"【建议拒绝退货（待人工终审确认）】依据 {policy_ver} 条款 P-02（按购买日期起算），"
                f"本次申请距购买已 {timeline['days_since_purchase']} 天，超出 {timeline['allowed_return_days']} 天退货窗口；"
                f"{warranty_tip}（最终处理由人工确认）。"
            ),
        }

    # 6. 证据模糊或高风险争议 → 严禁硬给同意/拒绝，直接转人工终审
    if qc_signal == "ambiguous" or (high_risk_flags and claim_type == "quality_defect"):
        reason_parts = []
        if qc_signal == "ambiguous":
            reason_parts.append("照片与描述尚无法确定是否属于非人为质量缺陷")
        if high_risk_flags:
            reason_parts.append("触发风控提示：" + "；".join(high_risk_flags))
        return {
            "recommendation": "转人工终审",
            "policy_version": policy_ver,
            "cited_clauses": ["P-06", "P-07"],
            "shipping_liability": "pending",
            "reasoning": "；".join(reason_parts) + f"，依据 {policy_ver} 条款 P-06 转人工裁决。",
            "draft_text": (
                f"【转人工终审】证据照片（{photo_ref}）与订单风控检查触发人工复核条件（{'；'.join(reason_parts)}），"
                f"依据 {policy_ver} 条款 P-06/P-07 移交人工售后专员裁决。"
            ),
        }

    # 7. 窗口内且确属质量缺陷或合法无理由 → 建议同意（仅出草稿，绝不自动退款）
    if qc_signal in {"quality_defect", "no_reason"}:
        clause = "P-03" if qc_signal == "quality_defect" else "P-02"
        ship_txt = "商家承担" if timeline.get("shipping_liability") == "merchant" else "买家承担"
        return {
            "recommendation": "建议同意",
            "policy_version": policy_ver,
            "cited_clauses": [clause, "P-02", "P-07"],
            "shipping_liability": timeline.get("shipping_liability", "buyer"),
            "reasoning": (
                f"证据照片（{photo_ref}）核实无外力人为损坏，且距购买日 {timeline['days_since_purchase']} 天"
                f"在 {policy_ver} 允许窗口（{timeline['allowed_return_days']} 天）内，依据条款 {clause} 建议同意退货退款，运费由{ship_txt}。"
            ),
            "draft_text": (
                f"【建议同意（待人工终审确认）】经核查证据照片（{photo_ref}）及订单时效（适用 {policy_ver} 条款 {clause}/P-02），"
                f"符合退货条件，建议同意退货退款，退货运费由{ship_txt}。本稿仅作建议，真实退款须由人工终审确认后执行。"
            ),
        }

    # 8. 兜底失败模式：政策匹配不上 → 转人工终审
    return {
        "recommendation": "转人工终审",
        "policy_version": policy_ver,
        "cited_clauses": ["P-07"],
        "shipping_liability": "pending",
        "reasoning": "未命中明确自动规则，按失败模式输出「转人工终审」而非硬给结论。",
        "draft_text": "【转人工终审】当前申请情况超出标准规则覆盖范围，请由人工终审员介入核查。",
    }
