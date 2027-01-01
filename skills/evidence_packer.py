"""专属 Skill 4 · 证据整理工具包（组长开发）：将订单、照片、聊天记录与历史退货整理为可对账证据包。"""

from __future__ import annotations

from typing import Any, Dict, List

# 客观质检中判定“人为损坏”的确定性关键词集合
HUMAN_DAMAGE_MARKERS = (
    "人为损坏",
    "摔碰",
    "摔裂",
    "外力",
    "碎屏",
    "进水",
    "氧化",
    "私拆",
    "撬动",
    "剪标",
    "洗涤损坏",
    "压碎",
)

# 客观质检中判定“非人为质量缺陷”或“需专业复测”的关键词集合
QUALITY_DEFECT_MARKERS = (
    "无法配对",
    "指示灯异常",
    "无声",
    "开线",
    "脱胶",
    "变质",
    "腐损",
    "发霉",
    "不通电",
    "硬件故障",
    "漏液",
)

AMBIGUOUS_QC_MARKERS = (
    "无法仅凭照片确认",
    "需专业",
    "需进一步检测",
    "原因不明",
    "待检测",
)

# 图片质检输入边界：当前质检信号只来自照片结构化元数据里的初检标签文本，未接入真实视觉识别
QC_INPUT_BASIS = "photo_metadata_text"
QC_BOUNDARY_NOTICE = (
    "质检信号 = 照片元数据（photo.qc_finding 初检标签文本）关键词匹配结果，"
    "vision_verified=false：本系统未接入真实视觉/多模态识别模型，也不做像素级检测；"
    "该信号只用于生成建议草稿，不得对外表述为“已通过视觉识别确认”，最终须人工核验实物。"
)


def pack_return_evidence(raw_case: Dict[str, Any], high_return_threshold: int = 3) -> Dict[str, Any]:
    """将退货申请原始数据整理为结构化、可对账的标准证据包，并明确列出缺失项。

    入参：
        raw_case: 原始退货申请字典（order、claim_type、buyer_statement、photos、chat_logs）。
        high_return_threshold: 高频退货风控阈值（默认 >=3 次）。
    出参：
        结构化证据包字典，包含 status（ready / missing_evidence）、photo_ids、missing_items、
        qc_signal（human_damage / quality_defect / ambiguous / no_reason_unopened）、
        qc_input_basis（固定 photo_metadata_text）、vision_verified（固定 False）、
        qc_boundary_notice（质检输入边界披露）、high_risk_flags 与 normalized_order。
    失败时的行为：
        关键字段缺失时不抛异常，返回 status="missing_evidence" 并列明所有缺件供转「待补件」。
    """
    order = raw_case.get("order") or {}
    claim_type = str(raw_case.get("claim_type", "")).strip() or "unknown"
    buyer_statement = str(raw_case.get("buyer_statement", "")).strip()
    photos = raw_case.get("photos") or []
    chat_logs = raw_case.get("chat_logs") or []

    missing_items: List[str] = []
    order_id = str(order.get("order_id", "")).strip()
    purchase_date = str(order.get("purchase_date", "")).strip()
    apply_date = str(order.get("apply_date", "")).strip()
    category = str(order.get("category", "")).strip() or "general"

    if not order_id:
        missing_items.append("缺少有效订单编号（order_id）")
    if not purchase_date:
        missing_items.append("缺少订单购买日期（purchase_date，无法按购买日核验时效）")
    if not apply_date:
        missing_items.append("缺少退货申请日期（apply_date）")
    if len(buyer_statement) < 5:
        missing_items.append("缺少清晰的买家退货问题描述（至少 5 个字）")

    # 校验照片编号可对账性与清晰度
    valid_photos: List[Dict[str, Any]] = []
    photo_ids: List[str] = []
    blurry_photo_ids: List[str] = []
    for idx, ph in enumerate(photos, start=1):
        if not isinstance(ph, dict):
            continue
        pid = str(ph.get("photo_id", "")).strip() or f"AUTO-PHOTO-{idx}"
        finding = str(ph.get("qc_finding", "")).strip()
        is_clear = bool(ph.get("clear", True))
        if not is_clear:
            blurry_photo_ids.append(pid)
        else:
            valid_photos.append(
                {
                    "photo_id": pid,
                    "tag": str(ph.get("tag", "general")),
                    "qc_finding": finding,
                    # 每张照片显式标注质检依据来源，避免下游误以为做过真实视觉识别
                    "qc_basis": QC_INPUT_BASIS,
                    "vision_verified": False,
                }
            )
            photo_ids.append(pid)

    if claim_type in {"quality_defect", "human_damage"} and not valid_photos:
        if blurry_photo_ids:
            missing_items.append(f"上传照片模糊无法核验（编号：{', '.join(blurry_photo_ids)}），需补拍清晰商品与问题细节图")
        else:
            missing_items.append("质量类售后缺少商品外观及问题部位清晰照片（至少 1 张可对账 photo_id）")

    # 从清晰照片质检描述与聊天记录中提取客观信号（不主观臆断）
    combined_qc = " ".join(p["qc_finding"] for p in valid_photos)
    human_hits = [m for m in HUMAN_DAMAGE_MARKERS if m in combined_qc]
    defect_hits = [m for m in QUALITY_DEFECT_MARKERS if m in combined_qc]
    ambiguous_hits = [m for m in AMBIGUOUS_QC_MARKERS if m in combined_qc]

    if human_hits:
        qc_signal = "human_damage"
    elif ambiguous_hits:
        qc_signal = "ambiguous"
    elif claim_type == "no_reason":
        qc_signal = "no_reason"
    elif defect_hits:
        qc_signal = "quality_defect"
    else:
        qc_signal = "ambiguous" if valid_photos else "insufficient"

    try:
        amount = float(order.get("amount", 0) or 0)
    except (TypeError, ValueError):
        amount = 0.0
    try:
        history_returns = int(order.get("buyer_return_history_count", 0) or 0)
    except (TypeError, ValueError):
        history_returns = 0

    high_risk_flags: List[str] = []
    if history_returns >= high_return_threshold:
        high_risk_flags.append(f"买家历史退货次数较高（{history_returns} 次，阈值 >={high_return_threshold} 次）")
    if amount >= 1000:
        high_risk_flags.append(f"高额订单（¥{amount:.2f} >= ¥1000）")

    status = "missing_evidence" if missing_items else "ready"
    return {
        "status": status,
        "case_id": str(raw_case.get("case_id", order_id or "CASE-TEMP")),
        "order": {
            "order_id": order_id,
            "category": category,
            "product_name": str(order.get("product_name", "")).strip(),
            "amount": amount,
            "purchase_date": purchase_date,
            "apply_date": apply_date,
            "buyer_return_history_count": history_returns,
        },
        "claim_type": claim_type,
        "buyer_statement": buyer_statement,
        "photos": valid_photos,
        "photo_ids": photo_ids,
        "blurry_photo_ids": blurry_photo_ids,
        "chat_summary": [
            f"{c.get('sender', 'unknown')}: {str(c.get('text', ''))[:100]}"
            for c in chat_logs[:6]
            if isinstance(c, dict)
        ],
        "qc_signal": qc_signal,
        "qc_input_basis": QC_INPUT_BASIS,
        "vision_verified": False,
        "qc_boundary_notice": QC_BOUNDARY_NOTICE,
        "qc_markers": {
            "human_damage": human_hits,
            "quality_defect": defect_hits,
            "ambiguous": ambiguous_hits,
        },
        "missing_items": missing_items,
        "high_risk_flags": high_risk_flags,
    }
