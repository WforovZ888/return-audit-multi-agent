"""统一配置加载模块：从 config.yaml 与环境变量读取参数，禁止在代码中硬编码密钥或端点。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """加载系统配置并应用环境变量覆盖（环境变量优先于 YAML 默认值）。

    入参：
        config_path: 可选自定义配置文件路径，默认读取项目根目录 config.yaml。
    出参：
        合并环境变量后的完整配置字典。
    失败时的行为：
        配置文件缺失或 YAML 格式非法时抛出异常，防止系统在错误配置下运行。
    """
    path = config_path or DEFAULT_CONFIG_PATH
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"配置文件内容非法：{path}")

    llm_cfg = raw.setdefault("llm", {})
    if os.getenv("LLM_ENABLED") is not None:
        llm_cfg["enabled"] = os.getenv("LLM_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}
    if os.getenv("LLM_PROVIDER"):
        llm_cfg["provider"] = os.getenv("LLM_PROVIDER", "").strip()
    if os.getenv("LLM_BASE_URL"):
        llm_cfg["base_url"] = os.getenv("LLM_BASE_URL", "").strip()
    if os.getenv("LLM_MODEL"):
        llm_cfg["model"] = os.getenv("LLM_MODEL", "").strip()
    return raw


def resolve_api_key(config: Dict[str, Any]) -> str:
    """按 config.yaml 指定的环境变量名读取 API Key，绝不从代码常量或配置文件明文读取。

    入参：
        config: 系统配置字典。
    出参：
        去掉首尾空白的密钥字符串；未配置时返回空字符串。
    失败时的行为：
        环境变量缺失时返回空字符串，不抛异常。
    """
    env_name = str(config.get("llm", {}).get("api_key_env", "LLM_API_KEY")).strip()
    return os.getenv(env_name, "").strip()


def resolve_path(rel_or_abs: str) -> Path:
    """将配置中的相对路径解析为基于项目根目录的绝对路径。

    入参：
        rel_or_abs: 相对或绝对路径字符串。
    出参：
        解析后的 Path 对象。
    失败时的行为：
        不抛异常。
    """
    p = Path(rel_or_abs)
    return p if p.is_absolute() else PROJECT_ROOT / p
