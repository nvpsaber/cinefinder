"""文本向量化：大模型 embedding API 为主，本地轻量向量降级。

有 base_url + api_key 时走 OpenAI 兼容的 /embeddings 接口；
否则用本地哈希 + 字符 n-gram 向量（无需模型，效果弱但可跑通全链路）。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.request

from . import settings

_cfg = settings.embedding_config()


def _api_embed(texts: list[str]) -> list[list[float]] | None:
    """调用 OpenAI 兼容 embedding 接口。失败返回 None，由调用方降级。"""
    if not (_cfg["base_url"] and _cfg["api_key"]):
        return None
    url = _cfg["base_url"].rstrip("/") + "/embeddings"
    payload = json.dumps({"model": _cfg["model"], "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_cfg['api_key']}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [d["embedding"] for d in sorted(data["data"], key=lambda x: x["index"])]
    except Exception:
        return None


def _local_embed(text: str, dim: int = 256) -> list[float]:
    """本地轻量向量：词/字 n-gram 哈希分桶 + L2 归一。
    语义能力有限，但同语言、相近措辞能召回，足以演示链路。
    """
    vec = [0.0] * dim
    tokens = re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+", text.lower())
    grams: list[str] = []
    for t in tokens:
        grams.append(t)
    # 中文相邻双字 + 英文词
    for i in range(len(tokens) - 1):
        if re.match(r"[\u4e00-\u9fff]$", tokens[i]) and re.match(r"[\u4e00-\u9fff]$", tokens[i + 1]):
            grams.append(tokens[i] + tokens[i + 1])
    for g in grams:
        h = int(hashlib.md5(g.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed(texts: list[str]) -> tuple[list[list[float]], str]:
    """批量向量化，返回 (向量列表, 使用的方式)。"""
    if _cfg["provider"] == "api":
        api_vectors = _api_embed(texts)
        if api_vectors:
            return api_vectors, "api"
    return [_local_embed(t) for t in texts], "local"


def cosine(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    dot = sum(a[i] * b[i] for i in range(n))
    na = math.sqrt(sum(x * x for x in a[:n]))
    nb = math.sqrt(sum(x * x for x in b[:n]))
    return dot / (na * nb) if na and nb else 0.0


def mode() -> str:
    return "api" if (_cfg["provider"] == "api" and _cfg["base_url"] and _cfg["api_key"]) else "local"
