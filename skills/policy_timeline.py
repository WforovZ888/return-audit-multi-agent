"""专属 Skill 7 · 条款与时效工具包（成员 C / 条款与时效 Agent）：严格按购买日期算时效与匹配政策版本。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.config import resolve_path


def load_policy_table(rules_path: str = "data/return_policies.yaml") -> List[Dict[str, Any]]:
    """读取带版本号与生效日期的退货政策规则表。

    入参：
        rules_path: 政策规则表 YAML 路径。
    出参：
        政策版本字典列表。
    失败时的行为：
        文件缺失或格式非法时抛出 ValueError。
    """
    path: Path = resolve_path(rules_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    versions = data.get("versions") if isinstance(data, dict) else None
    if not isinstance(versions, list) or not versions:
        raise ValueError(f"退货政策规则表格式非法：{path}")
    return versions


def _parse_iso_date(text: str) -> Optional[date]:
    """解析 YYYY-MM-DD 格式日期字符串。

    入参：
        text: 日期字符串。
    出参：
        解析成功的 date 对象；非法格式返回 None。
    失败时的行为：
        格式错误返回 None，不抛异常。
    """
    try:
        return date.fromisoformat(str(text).strip()[:10])
    except (TypeError, ValueError):
        return None


def evaluate_policy_and_timeline(
    order: Dict[str, Any],
    claim_type: str,
    qc_signal: str,
    rules_path: str = "data/return_policies.yaml",
    requested_policy_version: Optional[str] = None,
) -> Dict[str, Any]:
    """严格按订单购买日期（purchase_date）匹配政策版本并计算退货窗口、质保期与运费责任。

    入参：
        order: 标准化订单字典（含 purchase_date、apply_date、category）。
        claim_type: 申请类型（quality_defect / no_reason / human_damage）。
        qc_signal: 质检信号（quality_defect / human_damage / no_reason / ambiguous）。
        rules_path: 政策规则表路径。
        requested_policy_version: 可选外部传入的版本号（若与购买日对应版本冲突则标「按哪一版待确认」）。
    出参：
        包含 status（ok / version_conflict / invalid_date）、policy_version、date_basis、
        days_since_purchase、within_return_window、within_warranty、shipping_liability、
        applicable_clauses 与 notes 的结构化时效结论。
    失败时的行为：
        日期非法、申请日早于购买日或政策版本冲突时不硬下结论，返回对应异常状态转人工确认。
    """
    versions = load_policy_table(rules_path)
    p_date = _parse_iso_date(str(order.get("purchase_date", "")))
    a_date = _parse_iso_date(str(order.get("apply_date", "")))

    if p_date is None or a_date is None:
        return {
            "status": "invalid_date",
            "date_basis": "purchase_date",
            "policy_version": "unknown",
            "version_conflict": True,
            "notes": ["购买日期或申请日期缺失/格式非法，无法核算退货时效，需人工确认"],
        }

    # 硬性基准校验：一律按购买日期起算，严禁出现申请日期早于购买日期的异常数据
    days_since_purchase = (a_date - p_date).days
    if days_since_purchase < 0:
        return {
            "status": "invalid_date",
            "date_basis": "purchase_date",
            "policy_version": "unknown",
            "days_since_purchase": days_since_purchase,
            "version_conflict": True,
            "notes": [f"异常：申请日期（{a_date}）早于购买日期（{p_date}），请核查订单时间"],
        }

    # 按购买日期（purchase_date）匹配生效版本，绝不用申请日期（apply_date）选版本
    matched_versions: List[Dict[str, Any]] = []
    for ver in versions:
        v_from = _parse_iso_date(str(ver.get("effective_from", "")))
        v_to = _parse_iso_date(str(ver.get("effective_to", "")))
        if v_from and v_to and v_from <= p_date <= v_to:
            matched_versions.append(ver)

    if len(matched_versions) != 1:
        return {
            "status": "version_conflict",
            "date_basis": "purchase_date",
            "policy_version": "按哪一版待确认",
            "days_since_purchase": days_since_purchase,
            "version_conflict": True,
            "notes": [f"购买日期 {p_date} 命中 {len(matched_versions)} 个政策版本，标记「按哪一版待确认」转人工"],
        }

    policy = matched_versions[0]
    actual_ver = str(policy["version"])

    # 检测跨版本争议：例如买家主张按申请日新版，或外部显式传入冲突版本号
    if requested_policy_version and requested_policy_version.strip() != actual_ver:
        return {
            "status": "version_conflict",
            "date_basis": "purchase_date",
            "policy_version": "按哪一版待确认",
            "matched_by_purchase_date": actual_ver,
            "requested_version": requested_policy_version.strip(),
            "days_since_purchase": days_since_purchase,
            "version_conflict": True,
            "notes": [
                f"政策版本冲突：按购买日（{p_date}）应适用 {actual_ver}，但输入主张适用 {requested_policy_version}，标记「按哪一版待确认」"
            ],
        }

    # 检测“跨版本窗口”提醒（购买日与申请日落在不同版本区间时显式提示，仍严格以购买日版本为准）
    apply_matched = [
        str(v["version"])
        for v in versions
        if _parse_iso_date(str(v.get("effective_from", ""))) <= a_date <= _parse_iso_date(str(v.get("effective_to", "")))
    ]
    cross_version_notice = (
        f"注意：申请日（{a_date}）处于 {apply_matched[0]} 区间，但按条款 P-02 严格以购买日（{p_date}）适用版本 {actual_ver} 核算。"
        if apply_matched and apply_matched[0] != actual_ver
        else ""
    )

    categories = policy.get("categories", {})
    cat_key = str(order.get("category", "general")).strip()
    cat_rule = categories.get(cat_key) or categories.get("general")

    no_reason_days = int(cat_rule["no_reason_days"])
    quality_days = int(cat_rule["quality_return_days"])
    warranty_days = int(cat_rule["warranty_days"])

    if claim_type == "no_reason":
        allowed_days = no_reason_days
        window_type = "无理由退货期"
        within_window = no_reason_days > 0 and days_since_purchase <= no_reason_days
    else:
        allowed_days = quality_days
        window_type = "质量退货期"
        within_window = days_since_purchase <= quality_days

    within_warranty = days_since_purchase <= warranty_days
    liability_map = cat_rule.get("shipping_liability", {})
    effective_reason = "human_damage" if qc_signal == "human_damage" else claim_type
    shipping_liability = liability_map.get(effective_reason, "buyer")

    notes: List[str] = [
        f"按购买日（{p_date}）至申请日（{a_date}）共 {days_since_purchase} 天，适用政策版本 {actual_ver}（{cat_rule['label']}）。",
        f"{window_type}上限 {allowed_days} 天：{'在有效窗口内' if within_window else '已超出退货窗口'}；质保期 {warranty_days} 天：{'在质保期内' if within_warranty else '已过质保期'}。",
    ]
    if cross_version_notice:
        notes.append(cross_version_notice)

    return {
        "status": "ok",
        "date_basis": "purchase_date",
        "policy_version": actual_ver,
        "effective_from": policy["effective_from"],
        "effective_to": policy["effective_to"],
        "category_label": cat_rule["label"],
        "days_since_purchase": days_since_purchase,
        "window_type": window_type,
        "allowed_return_days": allowed_days,
        "within_return_window": within_window,
        "warranty_days": warranty_days,
        "within_warranty": within_warranty,
        "shipping_liability": shipping_liability,
        "version_conflict": False,
        "clauses": policy.get("clauses", {}),
        "notes": notes,
    }
