"""配置读取：从项目根 config.json 加载外部服务配置，缺失时给安全默认值。"""

from __future__ import annotations

import json
from pathlib import Path

from ..config import CONFIG_FILE


def _load() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def get(section: str, key: str, default=""):
    return _load().get(section, {}).get(key, default)


def tmdb_key() -> str:
    return str(get("tmdb", "api_key", "")).strip()


def tmdb_language() -> str:
    return str(get("tmdb", "language", "zh-CN")).strip() or "zh-CN"


def subtitle_provider() -> str:
    return str(get("subtitle", "provider", "opensubtitles")).strip() or "opensubtitles"


def subtitle_key() -> str:
    return str(get("subtitle", "api_key", "")).strip()


def embedding_config() -> dict:
    return {
        "provider": str(get("embedding", "provider", "api")).strip() or "api",
        "base_url": str(get("embedding", "base_url", "")).strip(),
        "api_key": str(get("embedding", "api_key", "")).strip(),
        "model": str(get("embedding", "model", "text-embedding-3-small")).strip(),
        "dim": int(get("embedding", "dim", 1536) or 1536),
        "fallback": str(get("embedding", "fallback", "local")).strip() or "local",
    }


def status() -> dict:
    """供界面显示外部服务是否就绪。"""
    ec = embedding_config()
    return {
        "tmdb": bool(tmdb_key()),
        "subtitle": bool(subtitle_key()),
        "embedding": bool(ec["base_url"] and ec["api_key"]),
        "embedding_model": ec["model"],
    }
