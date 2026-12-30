"""底座 Skill 3 · 审计日志器（组长开发）：双轨记录证据编号、规则版本、出稿结论、复核意见与人工终审决定。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import resolve_path


def record_audit_entry(
    config: Dict[str, Any],
    trace_id: str,
    case_id: str,
    order_id: str,
    evidence_photo_ids: List[str],
    policy_version: str,
    rule_hits: List[str],
    draft_conclusion: str,
    review_opinion: Dict[str, Any],
    final_recommendation: str,
    agent_traces: List[Dict[str, Any]],
    human_final_decision: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """将完整的多智能体执行轨迹与双轨裁决记录追加写入 logs/audit_trail.jsonl。

    入参：
        config: 系统配置字典（读取 logging.audit_log_path）。
        trace_id: 本次任务唯一追踪号。
        case_id: 业务案例编号。
        order_id: 订单编号。
        evidence_photo_ids: 可对账的证据照片编号列表。
        policy_version: 命中的退货政策版本号。
        rule_hits: 命中的政策条款编号列表。
        draft_conclusion: 裁决出稿 Agent 的建议结论（独立保存，与复核分轨）。
        review_opinion: 规则复核 Agent 的独立复核结论字典（独立保存，与出稿分轨）。
        final_recommendation: 编排底座汇总后的最终建议（永远不自动退款）。
        agent_traces: 按 Agent 记录的逐步骤执行轨迹列表。
        human_final_decision: 可选人工终审员最终确认记录（裁决初审阶段为 None）。
    出参：
        落盘成功的完整审计记录字典。
    失败时的行为：
        自动创建日志目录；发生磁盘 I/O 异常时向上抛出以便调用方告警。
    """
    log_path = resolve_path(config.get("logging", {}).get("audit_log_path", "logs/audit_trail.jsonl"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "audit_id": f"aud-{uuid.uuid4().hex[:10]}",
        "trace_id": trace_id,
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "case_id": case_id,
        "order_id": order_id,
        "evidence_photo_ids": evidence_photo_ids,
        "policy_version": policy_version,
        "rule_hits": rule_hits,
        # 双轨留痕：出稿结论与复核意见分开独立存储，支持事后倒查是哪个边界出了问题
        "draft_conclusion": draft_conclusion,
        "review_opinion": review_opinion,
        "final_recommendation": final_recommendation,
        "human_final_decision": human_final_decision,
        "agent_traces": agent_traces,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def append_human_decision_log(
    config: Dict[str, Any],
    trace_id: str,
    order_id: str,
    reviewer: str,
    decision: str,
    note: str,
) -> Dict[str, Any]:
    """追加记录人工终审员的最终确认决定，形成不可覆盖的审计闭环。

    入参：
        config: 系统配置字典。
        trace_id: 关联的原裁决追踪号。
        order_id: 关联订单号。
        reviewer: 人工终审员姓名或工号。
        decision: 人工终审决定（同意退货退款 / 拒绝退货 / 要求补件）。
        note: 人工终审说明。
    出参：
        写入成功的终审审计字典。
    失败时的行为：
        关键参数为空时抛出 ValueError，防止无理由或无署名终审。
    """
    if not reviewer.strip() or not decision.strip() or len(note.strip()) < 4:
        raise ValueError("人工终审必须填写审签人、最终决定以及不少于 4 个字的终审说明")
    log_path = resolve_path(config.get("logging", {}).get("audit_log_path", "logs/audit_trail.jsonl"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "audit_id": f"hum-{uuid.uuid4().hex[:10]}",
        "trace_id": trace_id,
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "event_type": "human_final_confirmation",
        "order_id": order_id,
        "human_final_decision": {
            "reviewer": reviewer.strip(),
            "decision": decision.strip(),
            "note": note.strip(),
        },
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def list_recent_audits(config: Dict[str, Any], limit: int = 30) -> List[Dict[str, Any]]:
    """倒序读取最近的审计日志记录。

    入参：
        config: 系统配置字典。
        limit: 读取条数上限。
    出参：
        审计记录列表。
    失败时的行为：
        日志文件尚不存在时返回空列表，不抛异常。
    """
    log_path: Path = resolve_path(config.get("logging", {}).get("audit_log_path", "logs/audit_trail.jsonl"))
    if not log_path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(rows[-max(1, limit) :]))
