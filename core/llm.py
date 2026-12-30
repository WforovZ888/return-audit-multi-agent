"""真实大模型调用封装：支持本地 Ollama 与 OpenAI 兼容端点，记录脱敏调用日志，不可用时透明降级。"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.config import resolve_api_key, resolve_path


def append_llm_log(log_path: Path, record: Dict[str, Any]) -> None:
    """向 JSONL 文件追加一条脱敏大模型调用日志。

    入参：
        log_path: 日志文件路径。
        record: 脱敏日志记录字典（严禁包含任何密钥）。
    出参：
        无返回值。
    失败时的行为：
        自动创建父目录；写入失败时抛出 OSError 以便上层感知。
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_recent_jsonl(log_path: Path, limit: int = 30) -> List[Dict[str, Any]]:
    """倒序读取最近的 JSONL 日志记录。

    入参：
        log_path: 日志文件路径。
        limit: 返回的最大条数。
    出参：
        按时间倒序排列的日志字典列表。
    失败时的行为：
        文件不存在或单行损坏时跳过损坏行并返回有效列表，不抛异常。
    """
    if not log_path.exists():
        return []
    items: List[Dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(items[-max(1, limit) :]))


def call_chat_completion(
    config: Dict[str, Any],
    agent_name: str,
    system_prompt: str,
    user_prompt: str,
    override_llm: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """调用本地 Ollama 或云端 OpenAI 兼容聊天模型；未配置密钥或超时时透明降级为规则模式。

    入参：
        config: 系统配置字典。
        agent_name: 发起调用的 Agent 名称（用于按 Agent 分轨审计）。
        system_prompt: 系统提示词。
        user_prompt: 用户提示词。
        override_llm: 可选请求级模型端点覆盖（base_url / model / api_key，密钥仅内存使用不落盘）。
    出参：
        包含 used_real_llm、content、request_id、provider、model、latency_ms、reason 的字典。
    失败时的行为：
        未启用、缺少密钥、网络超时或非 200 响应均安全降级并落盘日志，绝不抛出未捕获异常。
    """
    llm_cfg = config.get("llm", {})
    override = override_llm or {}
    enabled = bool(llm_cfg.get("enabled", True))
    provider = str(override.get("provider") or llm_cfg.get("provider", "openai_compatible")).strip()
    base_url = str(override.get("base_url") or llm_cfg.get("base_url", "")).strip().rstrip("/")
    model = str(override.get("model") or llm_cfg.get("model", "")).strip()
    api_key = str(override.get("api_key") or resolve_api_key(config)).strip()
    timeout = float(llm_cfg.get("timeout_seconds", 25))
    is_ollama = provider.lower() == "ollama" or "11434" in base_url
    log_path = resolve_path(config.get("logging", {}).get("llm_log_path", "logs/llm_calls.jsonl"))
    req_id = f"llm-{uuid.uuid4().hex[:10]}"
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def _finish(used: bool, content: str, latency_ms: int, reason: str, status: str) -> Dict[str, Any]:
        # 审计日志严禁记录 api_key，仅写入脱敏摘要、请求号、耗时与归属 Agent
        append_llm_log(
            log_path,
            {
                "timestamp": ts,
                "request_id": req_id,
                "agent": agent_name,
                "status": status,
                "provider": provider,
                "model": model,
                "latency_ms": latency_ms,
                "summary": (content or reason)[:120],
            },
        )
        return {
            "used_real_llm": used,
            "content": content,
            "request_id": req_id,
            "provider": provider,
            "model": model,
            "latency_ms": latency_ms,
            "reason": reason,
        }

    if not enabled:
        return _finish(False, "", 0, "LLM_DISABLED", "degraded_disabled")
    if not base_url or not model:
        return _finish(False, "", 0, "ENDPOINT_NOT_CONFIGURED", "degraded_unconfigured")
    if not is_ollama and bool(llm_cfg.get("require_api_key", True)) and not api_key:
        return _finish(False, "", 0, "API_KEY_MISSING", "degraded_missing_key")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "temperature": float(llm_cfg.get("temperature", 0.1)),
        "max_tokens": int(llm_cfg.get("max_tokens", 450)),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        latency = int(round((time.perf_counter() - t0) * 1000))
        if resp.status_code != 200:
            return _finish(False, "", latency, f"UPSTREAM_HTTP_{resp.status_code}", "degraded_http_error")
        body = resp.json()
        content = str(body["choices"][0]["message"]["content"]).strip()
        return _finish(True, content, latency, "OK", "real_llm")
    except Exception as exc:  # noqa: BLE001
        latency = int(round((time.perf_counter() - t0) * 1000))
        return _finish(False, "", latency, f"RUNTIME_{type(exc).__name__}", "degraded_exception")
