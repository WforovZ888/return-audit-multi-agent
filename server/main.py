"""FastAPI 入口：提供统一 JSON 结构 API、多智能体编排触发、人工终审确认与双轨日志查询。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from core.config import PROJECT_ROOT, load_config, resolve_api_key, resolve_path
from core.llm import read_recent_jsonl
from skills.audit_logger import append_human_decision_log, list_recent_audits
from skills.orchestrator_dispatch import dispatch_return_audit
from skills.policy_timeline import load_policy_table


class LlmOverride(BaseModel):
    """请求级可选模型端点覆盖（密钥仅内存使用不落盘）。"""

    provider: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None


class AuditRunRequest(BaseModel):
    """触发四 Agent 生成-验证编排的请求体。"""

    case: Dict[str, Any] = Field(..., description="待裁决的退货申请结构化数据")
    requested_policy_version: Optional[str] = Field(default=None, description="可选主张版本号（用于测试跨版本冲突）")
    injected_draft_override: Optional[Dict[str, Any]] = Field(default=None, description="可选植入错误出稿（仅用于评估演练）")
    llm_override: Optional[LlmOverride] = None


class HumanConfirmRequest(BaseModel):
    """人工终审员最终确认请求体（系统唯一允许记录最终退款/拒绝/补件决定的入口）。"""

    trace_id: str = Field(..., min_length=3, description="关联裁决追踪号")
    order_id: str = Field(..., min_length=2, description="关联订单编号")
    reviewer: str = Field(..., min_length=2, description="人工终审员姓名或工号")
    decision: str = Field(..., description="人工终审决定：同意退货退款 / 拒绝退货 / 要求补件")
    note: str = Field(..., min_length=4, description="不少于 4 个字的终审依据说明")


def ok_resp(data: Any) -> Dict[str, Any]:
    """构造统一成功响应字典。

    入参：
        data: 业务载荷。
    出参：
        {"ok": True, "data": data, "error": None}。
    失败时的行为：
        不抛异常。
    """
    return {"ok": True, "data": data, "error": None}


def err_resp(code: str, msg: str, status_code: int = 400) -> JSONResponse:
    """构造统一错误 JSONResponse。

    入参：
        code: 错误码字符串。
        msg: 面向用户的中文错误说明。
        status_code: HTTP 状态码。
    出参：
        JSONResponse 对象。
    失败时的行为：
        不抛异常。
    """
    return JSONResponse(status_code=status_code, content={"ok": False, "data": None, "error": {"code": code, "msg": msg}})


def create_app(config_path: Optional[Path] = None) -> FastAPI:
    """工厂函数：创建 CASE 02 退货质检与售后裁决多智能体 FastAPI 应用。

    入参：
        config_path: 可选测试隔离配置文件路径。
    出参：
        配置完成的 FastAPI 实例。
    失败时的行为：
        配置文件缺失时抛出异常阻止启动。
    """
    app = FastAPI(
        title="CASE 02 · 退货质检与售后裁决多智能体系统",
        version="1.0.0",
        description="《开源创新思维》第8组综合项目：生成—验证编排底座 + 4 个独立子 Agent + 7 个自研 Skill。",
    )
    app.state.config_path = config_path

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    def _cfg() -> Dict[str, Any]:
        return load_config(app.state.config_path)

    @app.exception_handler(HTTPException)
    async def on_http_exc(_req: Request, exc: HTTPException) -> JSONResponse:
        return err_resp(f"HTTP_{exc.status_code}", str(exc.detail), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def on_unexpected(_req: Request, exc: Exception) -> JSONResponse:
        return err_resp("INTERNAL_ERROR", f"内部异常：{type(exc).__name__}", status_code=500)

    @app.get("/api/health")
    def api_health() -> Dict[str, Any]:
        """健康检查接口：返回系统版本、模型就绪态与治理红线状态。

        入参：无。
        出参：统一成功响应。
        失败时的行为：全局异常拦截转统一错误结构。
        """
        cfg = _cfg()
        llm_cfg = cfg.get("llm", {})
        provider = str(llm_cfg.get("provider", "openai_compatible"))
        base_url = str(llm_cfg.get("base_url", ""))
        is_ollama = provider.lower() == "ollama" or "11434" in base_url
        return ok_resp(
            {
                "status": "ok",
                "case_id": cfg.get("app", {}).get("case_id", "CASE-02"),
                "mode": "generator_verifier",
                "simulated": True,
                "llm_ready": bool(llm_cfg.get("enabled", True)) and (is_ollama or bool(resolve_api_key(cfg))),
                "model": llm_cfg.get("model", ""),
                "require_human_confirmation": True,
                "refund_api_visible_to_agents": False,
                "verifier_sees_generator_reasoning": False,
            }
        )

    @app.get("/api/samples")
    def api_samples() -> Dict[str, Any]:
        """获取内置 5 条典型演示退货案例。

        入参：无。
        出参：包含样例列表的统一成功响应。
        失败时的行为：样例文件缺失返回空列表。
        """
        p = PROJECT_ROOT / "data" / "sample_cases.json"
        items = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        return ok_resp({"count": len(items), "items": items})

    @app.get("/api/policies")
    def api_policies() -> Dict[str, Any]:
        """获取全部带版本号与生效日期的退货政策规则表。

        入参：无。
        出参：版本列表统一成功响应。
        失败时的行为：规则表损坏返回 500 统一错误响应。
        """
        cfg = _cfg()
        rules_path = str(cfg.get("policy", {}).get("rules_path", "data/return_policies.yaml"))
        versions = load_policy_table(rules_path)
        return ok_resp({"count": len(versions), "versions": versions})

    @app.post("/api/audit/run")
    def api_run_audit(req: AuditRunRequest) -> Any:
        """执行 4 Agent 生成-验证全链路裁决与复核，并落盘双轨审计日志。

        入参：
            req: AuditRunRequest（含待审案例、可选版本冲突与植入错误覆盖）。
        出参：
            统一成功响应，含四 Agent 轨迹、契约校验结果、复核意见与人工闸门声明。
        失败时的行为：
            契约校验失败或隔离违规返回 HTTP 400 统一错误响应。
        """
        cfg = _cfg()
        override = req.llm_override.model_dump(exclude_none=True) if req.llm_override else None
        try:
            result = dispatch_return_audit(
                raw_case=req.case,
                config=cfg,
                override_llm=override,
                requested_policy_version=req.requested_policy_version,
                injected_draft_override=req.injected_draft_override,
            )
            return ok_resp(result)
        except (ValueError, RuntimeError) as exc:
            return err_resp("AUDIT_DISPATCH_REJECTED", str(exc), status_code=400)

    @app.post("/api/audit/human-confirm")
    def api_human_confirm(req: HumanConfirmRequest) -> Any:
        """人工终审确认接口：记录终审员最终决定，绝不替代财务自动打款。

        入参：
            req: HumanConfirmRequest。
        出参：
            落盘成功的终审记录。
        失败时的行为：
            决定值非法或终审说明不足返回 HTTP 400 统一错误响应。
        """
        allowed = {"同意退货退款", "拒绝退货", "要求补件"}
        if req.decision not in allowed:
            return err_resp("INVALID_DECISION", f"最终决定必须为 {sorted(allowed)} 之一", status_code=400)
        cfg = _cfg()
        try:
            rec = append_human_decision_log(
                config=cfg,
                trace_id=req.trace_id,
                order_id=req.order_id,
                reviewer=req.reviewer,
                decision=req.decision,
                note=req.note,
            )
            return ok_resp(rec)
        except ValueError as exc:
            return err_resp("INVALID_CONFIRMATION", str(exc), status_code=400)

    @app.get("/api/audit/logs")
    def api_audit_logs(limit: int = 20) -> Dict[str, Any]:
        """查询最近的双轨审计与人工终审日志。

        入参：
            limit: 返回条数上限（1–50）。
        出参：
            统一成功响应。
        失败时的行为：
            文件未生成时返回空列表。
        """
        cfg = _cfg()
        safe_limit = max(1, min(int(limit), int(cfg.get("logging", {}).get("max_recent_logs", 50))))
        items = list_recent_audits(cfg, limit=safe_limit)
        return ok_resp({"count": len(items), "items": items})

    @app.get("/api/llm/logs")
    def api_llm_logs(limit: int = 20) -> Dict[str, Any]:
        """查询最近脱敏大模型调用日志。

        入参：
            limit: 返回条数上限（1–50）。
        出参：
            统一成功响应。
        失败时的行为：
            文件未生成时返回空列表。
        """
        cfg = _cfg()
        safe_limit = max(1, min(int(limit), int(cfg.get("logging", {}).get("max_recent_logs", 50))))
        log_path = resolve_path(cfg.get("logging", {}).get("llm_log_path", "logs/llm_calls.jsonl"))
        items = read_recent_jsonl(log_path, limit=safe_limit)
        return ok_resp({"count": len(items), "items": items})

    @app.get("/", include_in_schema=False)
    def serve_index() -> Any:
        index_file = PROJECT_ROOT / "index.html"
        if not index_file.exists():
            return err_resp("NOT_FOUND", "index.html 不存在", status_code=404)
        return FileResponse(index_file)

    return app


app = create_app()
