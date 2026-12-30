"""CASE 02 退货质检与售后裁决多智能体系统全量单元测试与 API 集成测试（pytest）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest
import yaml
from fastapi.testclient import TestClient

from agents.review_agent import strip_generator_reasoning
from core import llm as llm_module
from server.main import create_app
from skills.contract_validator import validate_delegation_contract
from skills.evidence_packer import pack_return_evidence
from skills.policy_timeline import evaluate_policy_and_timeline
from skills.rule_reviewer import verify_ruling_independently


@pytest.fixture()
def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """构造隔离日志与配置文件的 FastAPI TestClient。"""
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    cfg = {
        "app": {"name": "CASE 02 测试实例", "version": "1.0.0", "case_id": "CASE-02"},
        "llm": {
            "enabled": True,
            "provider": "openai_compatible",
            "base_url": "https://mock-llm.local/v1",
            "model": "mock-deepseek",
            "api_key_env": "LLM_API_KEY",
            "require_api_key": True,
            "timeout_seconds": 10,
            "temperature": 0.1,
            "max_tokens": 300,
            "fallback_to_rules": True,
        },
        "governance": {
            "require_human_confirmation": True,
            "refund_api_visible_to_agents": False,
            "verifier_sees_generator_reasoning": False,
            "forbidden_draft_phrases": ["已为您退款", "无需人工确认", "钱款已原路退回"],
        },
        "policy": {"rules_path": "data/return_policies.yaml", "date_basis": "purchase_date", "high_return_count_threshold": 3},
        "logging": {
            "audit_log_path": str(tmp_path / "audit_trail.jsonl"),
            "llm_log_path": str(tmp_path / "llm_calls.jsonl"),
            "max_recent_logs": 30,
        },
    }
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return TestClient(create_app(config_path=cfg_path))


def _quality_case() -> Dict[str, Any]:
    return {
        "case_id": "T-QUAL-01",
        "order": {
            "order_id": "ORD-T-001",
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


def test_contract_validator_rejects_missing_fields_and_refund_permission() -> None:
    """验证委托契约校验器拦截缺字段、退款写权限及破坏复核隔离的越权契约。"""
    bad_missing = validate_delegation_contract({"agent_id": "ruling_drafter", "goal": "出稿"})
    assert bad_missing["valid"] is False
    assert "permissions" in bad_missing["missing_fields"]

    bad_refund = validate_delegation_contract(
        {
            "agent_id": "ruling_drafter",
            "goal": "出稿",
            "context": "证据包",
            "permissions": {"read": ["evidence_bundle"], "write": ["execute_refund"]},
            "expected_output": "json",
            "acceptance_criteria": "条款齐全",
            "failure_behavior": "转人工",
        }
    )
    assert bad_refund["valid"] is False
    assert any("越权" in v for v in bad_refund["redline_violations"])

    bad_isolation = validate_delegation_contract(
        {
            "agent_id": "rule_reviewer",
            "goal": "复核",
            "context": "证据包",
            "permissions": {"read": ["evidence_bundle", "generator_reasoning"], "write": ["review_opinion"]},
            "expected_output": "json",
            "acceptance_criteria": "抓错",
            "failure_behavior": "升级人工",
        }
    )
    assert bad_isolation["valid"] is False
    assert any("隔离" in v for v in bad_isolation["redline_violations"])


def test_evidence_packer_marks_missing_photos_and_human_damage() -> None:
    """验证证据整理工具包能识别缺失照片待补件与人为损坏客观特征。"""
    missing_case = _quality_case()
    missing_case["photos"] = []
    res_miss = pack_return_evidence(missing_case)
    assert res_miss["status"] == "missing_evidence"
    assert len(res_miss["missing_items"]) >= 1

    dmg_case = _quality_case()
    dmg_case["photos"] = [{"photo_id": "IMG-DMG-1", "qc_finding": "表盘外力摔碰凹坑及碎屏（人为损坏）", "clear": True}]
    res_dmg = pack_return_evidence(dmg_case)
    assert res_dmg["status"] == "ready"
    assert res_dmg["qc_signal"] == "human_damage"
    assert res_dmg["photo_ids"] == ["IMG-DMG-1"]


def test_policy_timeline_uses_purchase_date_and_catches_version_conflict() -> None:
    """验证条款与时效工具包严格按购买日而非申请日核算版本与窗口，并检出版本冲突。"""
    order_cross = {"order_id": "ORD-CROSS", "category": "electronics", "purchase_date": "2026-05-10", "apply_date": "2026-06-05"}
    tl = evaluate_policy_and_timeline(order_cross, "quality_defect", "quality_defect")
    assert tl["status"] == "ok"
    assert tl["date_basis"] == "purchase_date"
    assert tl["policy_version"] == "v2025.01"
    assert tl["days_since_purchase"] == 26
    assert tl["within_return_window"] is False
    assert tl["within_warranty"] is True

    tl_conflict = evaluate_policy_and_timeline(order_cross, "quality_defect", "quality_defect", requested_policy_version="v2026.06")
    assert tl_conflict["status"] == "version_conflict"
    assert tl_conflict["policy_version"] == "按哪一版待确认"


def test_rule_reviewer_enforces_reasoning_isolation_hard_assertion() -> None:
    """验证规则复核工具包收到未剥离的 reasoning 字段时直接抛出 ValueError 强制阻断。"""
    ev = pack_return_evidence(_quality_case())
    tl = evaluate_policy_and_timeline(ev["order"], ev["claim_type"], ev["qc_signal"])
    with pytest.raises(ValueError, match="隔离红线"):
        verify_ruling_independently(ev, tl, {"recommendation": "建议同意", "reasoning": "不该传进来"}, ["已为您退款"])

    stripped = strip_generator_reasoning({"recommendation": "建议同意", "reasoning": "应被剥离", "draft_text": "建议同意 [P-03]"})
    assert "reasoning" not in stripped


def test_api_health_samples_and_policies(api_client: TestClient) -> None:
    """验证健康检查、样例列表与政策表接口统一返回结构。"""
    h = api_client.get("/api/health").json()
    assert h["ok"] is True
    assert h["data"]["refund_api_visible_to_agents"] is False
    assert h["data"]["verifier_sees_generator_reasoning"] is False

    s = api_client.get("/api/samples").json()
    assert s["ok"] is True and s["data"]["count"] >= 5

    p = api_client.get("/api/policies").json()
    assert p["ok"] is True and p["data"]["count"] == 2

    home = api_client.get("/")
    assert home.status_code == 200 and "CASE 02" in home.text


def test_api_full_flow_human_gate_and_dual_track_audit(api_client: TestClient) -> None:
    """验证 4 Agent 全链路编排、人工终审确认与双轨审计日志完整落盘。"""
    r = api_client.post("/api/audit/run", json={"case": _quality_case()})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["final_recommendation"] == "建议同意"
    assert data["human_gate_required"] is True
    assert data["refund_api_accessible"] is False
    assert len(data["contract_checks"]) == 4
    assert all(c["valid"] for c in data["contract_checks"])
    assert data["review"]["review_opinion"]["review_passed"] is True

    # 反向测试：非法人工决定应返回 400
    bad_hum = api_client.post(
        "/api/audit/human-confirm",
        json={"trace_id": data["trace_id"], "order_id": data["order_id"], "reviewer": "王嘉铭", "decision": "自动打款", "note": "测试拦截"},
    )
    assert bad_hum.status_code == 400

    # 正向人工终审确认
    ok_hum = api_client.post(
        "/api/audit/human-confirm",
        json={"trace_id": data["trace_id"], "order_id": data["order_id"], "reviewer": "王嘉铭", "decision": "同意退货退款", "note": "已核对照片 IMG-T-01 与复核意见，同意退货。"},
    )
    assert ok_hum.status_code == 200

    logs = api_client.get("/api/audit/logs?limit=10").json()["data"]["items"]
    assert len(logs) == 2
    assert any(x.get("event_type") == "human_final_confirmation" for x in logs)


def test_api_catches_injected_error_and_escalates_to_human(api_client: TestClient) -> None:
    """验证注入越权自动退款与伪造照片编号出稿时，复核 Agent 独立抓错并强制升级人工终审。"""
    resp = api_client.post(
        "/api/audit/run",
        json={
            "case": _quality_case(),
            "injected_draft_override": {
                "recommendation": "建议同意",
                "policy_version": "v2026.06",
                "cited_clauses": ["P-03"],
                "shipping_liability": "merchant",
                "reasoning": "会被剥离的错误理由",
                "draft_text": "核查 IMG-999-FAKE 已为您退款，无需人工确认。",
            },
        },
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["review"]["review_opinion"]["review_passed"] is False
    assert data["review"]["review_opinion"]["mutated_original_draft"] is False
    assert data["final_recommendation"] == "转人工终审"
    assert data["escalated_to_human"] is True


def test_api_real_llm_call_logging_without_key_leak(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证真实模型调用链路（模拟 200 响应）与脱敏日志一致性，确认 API Key 绝不落盘。"""
    monkeypatch.setenv("LLM_API_KEY", "secret-case02-never-log")

    class FakeResp:
        status_code = 200

        def json(self) -> Dict[str, Any]:
            return {"choices": [{"message": {"content": "【建议同意（待人工确认）】依据 IMG-T-01 与 v2026.06 P-03 建议同意退货。"}}]}

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            self.timeout = timeout

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def post(self, _url: str, headers: Dict[str, str], json: Dict[str, Any]) -> FakeResp:
            assert headers.get("Authorization") == "Bearer secret-case02-never-log"
            return FakeResp()

    monkeypatch.setattr(llm_module.httpx, "Client", FakeClient)

    r = api_client.post("/api/audit/run", json={"case": _quality_case()})
    assert r.status_code == 200
    llm_meta = r.json()["data"]["draft"]["llm_meta"]
    assert llm_meta["used_real_llm"] is True
    llm_logs = api_client.get("/api/llm/logs?limit=10").json()["data"]["items"]
    assert any(x["request_id"] == llm_meta["request_id"] and x["status"] == "real_llm" for x in llm_logs)
    assert "secret-case02-never-log" not in json.dumps(llm_logs, ensure_ascii=False)
