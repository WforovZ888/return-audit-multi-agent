"""Agent 2 裁决出稿「模型润色后置校验」测试（pytest）。

背景：出稿方的结论与条款由确定性规则锚定，只有话术正文可能被大模型润色。若润色稿丢掉了
条款编号或「人工终审确认」声明，结构化字段看起来仍正确、对外话术却失去可追溯性与人工闸门，
现有复核（只按字段比对结论、按正文查越权词）并不会拦住这类退化。因此 Agent 2 必须自检。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import pytest

from agents import ruling_agent
from agents.ruling_agent import check_polished_draft_text, run_ruling_agent
from skills.evidence_packer import pack_return_evidence
from skills.policy_timeline import evaluate_policy_and_timeline


def _case() -> Dict[str, Any]:
    return {
        "case_id": "T-POST-01",
        "order": {
            "order_id": "ORD-T-POST",
            "category": "electronics",
            "product_name": "降噪耳机 Pro",
            "amount": 399.0,
            "purchase_date": "2026-12-12",
            "apply_date": "2026-12-24",
            "buyer_return_history_count": 0,
        },
        "claim_type": "quality_defect",
        "buyer_statement": "正常使用一周右耳无声，无摔碰。",
        "photos": [{"photo_id": "IMG-T-01", "qc_finding": "外观完好无磕碰，指示灯异常常红，无法配对", "clear": True}],
        "chat_logs": [],
    }


def _facts() -> tuple:
    evidence = pack_return_evidence(_case())
    timeline = evaluate_policy_and_timeline(evidence["order"], evidence["claim_type"], evidence["qc_signal"])
    return evidence, timeline


def _stub_llm(monkeypatch: pytest.MonkeyPatch, content: Optional[str], used_real_llm: bool = True) -> None:
    """把大模型调用替换成固定返回，避免测试依赖外部网络与密钥。"""

    def fake_call(
        config: Dict[str, Any],
        agent_name: str,
        system_prompt: str,
        user_prompt: str,
        override_llm: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        return {
            "used_real_llm": used_real_llm,
            "content": content,
            "provider": "mock",
            "model": "mock-1",
            "request_id": "req-mock-post-check",
            "latency_ms": 3,
            "reason": "MOCK_LLM",
        }

    monkeypatch.setattr(ruling_agent, "call_chat_completion", fake_call)


def test_post_check_unit_rules() -> None:
    """后置校验单元规则：正文必须同时含条款编号与人工终审声明，空文本直接拒绝。"""
    assert check_polished_draft_text("依据 P-03 建议同意退货，待人工终审确认。") == (True, "accepted")
    assert check_polished_draft_text("")[1] == "empty_polished_text"
    assert check_polished_draft_text("经核查照片无异常，建议同意退货。")[1] == "polished_text_missing_clause_citation"
    assert check_polished_draft_text("依据 P-03 建议同意退货。")[1] == "polished_text_missing_human_gate_notice"


def test_rejects_polish_without_clause_and_falls_back_to_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    """润色稿丢失条款编号时必须弃用，正文回退到规则基线（基线本身含 P-03 与人工终审声明）。"""
    evidence, timeline = _facts()
    _stub_llm(monkeypatch, "经核查 IMG-T-01 外观完好，建议同意退货退款。")

    res = run_ruling_agent(evidence, timeline, {"llm": {}})

    assert res["llm_meta"]["used_real_llm"] is True
    assert res["llm_meta"]["post_check"] == "rejected:polished_text_missing_clause_citation"
    assert res["draft"]["draft_text"] != "经核查 IMG-T-01 外观完好，建议同意退货退款。"
    assert "P-03" in res["draft"]["draft_text"]
    assert "人工终审确认" in res["draft"]["draft_text"]
    assert res["draft"]["recommendation"] == "建议同意"


def test_rejects_polish_without_human_gate_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    """润色稿丢失「人工终审确认」声明时必须弃用，避免对外话术绕过人工闸门。"""
    evidence, timeline = _facts()
    _stub_llm(monkeypatch, "依据 P-03 及 IMG-T-01 建议同意退货退款。")

    res = run_ruling_agent(evidence, timeline, {"llm": {}})

    assert res["llm_meta"]["post_check"] == "rejected:polished_text_missing_human_gate_notice"
    assert "人工终审" in res["draft"]["draft_text"]


def test_accepts_compliant_polish(monkeypatch: pytest.MonkeyPatch) -> None:
    """合规润色稿（含条款编号 + 人工终审声明）应被采纳，正文使用模型输出。"""
    evidence, timeline = _facts()
    polished = "【建议同意（待人工终审确认）】依据 P-03 及 IMG-T-01，外观完好且无法配对，建议同意退货退款。"
    _stub_llm(monkeypatch, polished)

    res = run_ruling_agent(evidence, timeline, {"llm": {}})

    assert res["llm_meta"]["post_check"] == "accepted"
    assert res["draft"]["draft_text"] == polished


def test_post_check_skipped_when_llm_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """模型不可用（透明降级）时不触发后置校验，直接用规则基线正文并标明 skipped。"""
    evidence, timeline = _facts()
    _stub_llm(monkeypatch, None, used_real_llm=False)

    res = run_ruling_agent(evidence, timeline, {"llm": {}})

    assert res["llm_meta"]["degraded"] is True
    assert res["llm_meta"]["post_check"] == "skipped_no_real_llm"
    assert "P-03" in res["draft"]["draft_text"]
