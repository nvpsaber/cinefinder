"""智能模块的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CatalogEntry:
    """片单里的一部片子。"""
    id: str                      # TMDB id 或演示 id
    title: str                   # 中文名
    original_title: str = ""     # 原名
    year: int | None = None
    kind: str = "movie"          # movie / tv
    overview: str = ""           # 简介（辅助语义匹配）
    source: str = "tmdb"         # tmdb / demo


@dataclass
class SubtitleDoc:
    """一部片子的字幕文档（带时间轴）。"""
    entry: CatalogEntry
    cues: list                   # list[Cue]，来自 subtitle.py
    language: str = "zh"
    source: str = "remote"       # remote / demo / local
    note: str = ""               # 来源说明/降级原因


@dataclass
class Segment:
    """语义切段：若干相邻字幕行合并成一段，自带起止时间。"""
    id: str
    entry_id: str
    title: str
    kind: str
    start: float
    end: float
    text: str
    vector: list[float] = field(default_factory=list)


@dataclass
class SegmentHit:
    """语义检索命中。"""
    segment: Segment
    score: float
    matched_text: str = ""


@dataclass
class ResolveResult:
    """一次完整解析的结果，供界面展示。"""
    query: str                   # 用户的描述/歌词
    scope: str                   # 条件式范围
    entries: list[CatalogEntry] = field(default_factory=list)
    docs: list[SubtitleDoc] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    hits: list[SegmentHit] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # 降级/跳过原因
