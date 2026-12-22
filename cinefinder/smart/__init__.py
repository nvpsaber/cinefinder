"""智能找片段模块（V2）。

链路：条件式范围 → 片单 → 联网字幕 → 语义切段索引 → 语义检索 → 关联本地片源 → 批量剪辑。

外部服务（TMDB / 字幕源 / embedding API）均通过 config.json 配置，
留空时自动降级为内置演示数据或本地轻量算法，保证骨架可运行。
"""

from .models import CatalogEntry, SubtitleDoc, Segment, SegmentHit, ResolveResult

__all__ = [
    "CatalogEntry", "SubtitleDoc", "Segment", "SegmentHit", "ResolveResult",
]
