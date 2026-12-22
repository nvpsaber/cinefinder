"""字幕解析与分词工具。

支持 SRT / WebVTT 两种格式，输出统一的 Cue 结构。
中文检索的关键：FTS5 默认按空格分词，中文没有空格，
因此入库前先做「中文字按单字 + 英文按词」的分词，写入独立的 seg 字段。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# 时间轴：00:01:02,345 / 00:01:02.345 / 00:01:02 / 01:02.345 / 01:02 / 62.3
_TIME_RE = re.compile(
    r"^(?P<h>\d{1,3}):(?P<m>\d{1,2}):(?P<s>\d{1,2})(?:[,.](?P<ms>\d{1,3}))?"
    r"|^(?P<m2>\d{1,3}):(?P<s2>\d{1,2})(?:[,.](?P<ms2>\d{1,3}))?"
)


@dataclass
class Cue:
    index: int
    start: float          # 秒
    end: float            # 秒
    text: str             # 原始文本（可能多行）
    source: str = "srt"   # srt / vtt


def _frac_to_seconds(frac: str | None) -> float:
    """小数部分转秒：'.5' -> 0.5, '.05' -> 0.05, '345' -> 0.345。"""
    if not frac:
        return 0.0
    return int(frac) / (10 ** len(frac))


def parse_time(raw: str) -> float:
    """把时间戳转成秒。支持 HH:MM:SS.mmm / HH:MM:SS / MM:SS / 纯秒数。"""
    raw = raw.strip()
    m = _TIME_RE.search(raw)
    if m:
        if m.group("h") is not None:
            h, mi, s = int(m.group("h")), int(m.group("m")), int(m.group("s"))
            frac = m.group("ms")
        else:
            h, mi, s = 0, int(m.group("m2")), int(m.group("s2"))
            frac = m.group("ms2")
        return h * 3600 + mi * 60 + s + _frac_to_seconds(frac)
    try:
        return float(raw)  # 纯秒数 62.3
    except ValueError as exc:
        raise ValueError(f"无法解析时间戳: {raw!r}") from exc


def format_time(seconds: float) -> str:
    """秒 -> 00:01:02.345，供 ffmpeg / 展示使用。"""
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def parse_srt(content: str) -> list[Cue]:
    """解析 SRT 文本。"""
    content = content.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n{2,}", content.strip())
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if len(lines) < 2:
            continue
        # 第一行是序号（可能缺失），找含 --> 的时间行
        t_idx = next((i for i, ln in enumerate(lines[:3]) if "-->" in ln), None)
        if t_idx is None:
            continue
        parts = [p.strip() for p in lines[t_idx].split("-->")]
        if len(parts) < 2:
            continue
        try:
            start = parse_time(parts[0])
            end = parse_time(parts[1].split()[0])
        except ValueError:
            continue
        text = " ".join(ln.strip() for ln in lines[t_idx + 1:]).strip()
        if not text:
            continue
        idx = int(lines[0]) if t_idx == 1 and lines[0].strip().isdigit() else len(cues) + 1
        cues.append(Cue(idx, start, end, text, "srt"))
    return cues


def parse_vtt(content: str) -> list[Cue]:
    """解析 WebVTT 文本（忽略 NOTE / STYLE 块）。"""
    content = content.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    body = content.split("\n\n", 1)[1] if "\n\n" in content else content
    blocks = re.split(r"\n{2,}", body.strip())
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        t_idx = next((i for i, ln in enumerate(lines[:3]) if "-->" in ln), None)
        if t_idx is None:
            continue
        parts = [p.strip() for p in lines[t_idx].split("-->")]
        try:
            start = parse_time(parts[0])
            end = parse_time(parts[1].split()[0])
        except (ValueError, IndexError):
            continue
        text = " ".join(ln.strip() for ln in lines[t_idx + 1:]).strip()
        if not text:
            continue
        cues.append(Cue(len(cues) + 1, start, end, text, "vtt"))
    return cues


def parse_file(path: str | Path) -> list[Cue]:
    """按扩展名自动选择 SRT / VTT 解析器。"""
    p = Path(path)
    content = p.read_text(encoding="utf-8-sig", errors="replace")
    if p.suffix.lower() in {".vtt", ".webvtt"}:
        return parse_vtt(content)
    return parse_srt(content)


def segment(text: str) -> str:
    """为 FTS5 生成可检索文本：中文按单字切分，英文/数字按词切分。

    例：'I will always love you 我爱你' ->
        'i will always love you 我 爱 你'
    这样 FTS5 的 unicode61 分词器即可同时命中中英文子串。
    """
    tokens: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            tokens.append("".join(buf))
            buf.clear()

    for ch in text.lower():
        if "\u4e00" <= ch <= "\u9fff":
            flush()
            tokens.append(ch)          # 中文按单字切分，各自独立成词
        elif ch.isalnum() or ch == "'":
            buf.append(ch)             # 英文/数字累积成词
        else:
            flush()
    flush()
    return " ".join(tokens)


def build_query(text: str) -> str:
    """把用户输入转成 FTS5 MATCH 表达式（各词 OR，便于召回）。"""
    seg = segment(text)
    words = [w for w in seg.split() if w]
    if not words:
        return '""'
    return " OR ".join(f'"{w}"' for w in words)
