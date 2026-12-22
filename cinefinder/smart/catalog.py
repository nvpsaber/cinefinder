"""条件式范围 → 具体片单。

有 TMDB key 走真实 API（搜索关键词 / 类型 / 系列）；
没有 key 时用内置演示片单库降级，保证链路可跑通。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from . import settings
from .models import CatalogEntry

# 内置演示片单库：覆盖用户举例的几类条件，供无 key 时跑通全链路。
# 每部的字幕由 subtitles.py 的演示源提供（带时间轴）。
DEMO_CATALOG: dict[str, list[CatalogEntry]] = {
    "漫威": [
        CatalogEntry("demo_ironman", "钢铁侠", "Iron Man", 2008, "movie", "托尼·斯塔克成为钢铁侠", "demo"),
        CatalogEntry("demo_avengers", "复仇者联盟", "The Avengers", 2012, "movie", "超级英雄集结", "demo"),
        CatalogEntry("demo_endgame", "复仇者联盟4：终局之战", "Avengers: Endgame", 2019, "movie", "终极之战", "demo"),
    ],
    "marvel": [
        CatalogEntry("demo_ironman", "钢铁侠", "Iron Man", 2008, "movie", "托尼·斯塔克成为钢铁侠", "demo"),
        CatalogEntry("demo_avengers", "复仇者联盟", "The Avengers", 2012, "movie", "超级英雄集结", "demo"),
        CatalogEntry("demo_endgame", "复仇者联盟4：终局之战", "Avengers: Endgame", 2019, "movie", "终极之战", "demo"),
    ],
    "喜剧": [
        CatalogEntry("demo_dachaosheng", "大话西游之月光宝盒", "A Chinese Odyssey", 1995, "movie", "至尊宝与紫霞的穿越爱情", "demo"),
        CatalogEntry("demo_bumen", "布达佩斯大饭店", "The Grand Budapest Hotel", 2014, "movie", "韦斯·安德森式喜剧", "demo"),
    ],
    "comedy": [
        CatalogEntry("demo_dachaosheng", "大话西游之月光宝盒", "A Chinese Odyssey", 1995, "movie", "至尊宝与紫霞的穿越爱情", "demo"),
        CatalogEntry("demo_bumen", "布达佩斯大饭店", "The Grand Budapest Hotel", 2014, "movie", "韦斯·安德森式喜剧", "demo"),
    ],
    "指环王": [
        CatalogEntry("demo_fellowship", "指环王1：护戒使者", "The Fellowship of the Ring", 2001, "movie", "护戒远征队启程", "demo"),
        CatalogEntry("demo_twotowers", "指环王2：双塔奇兵", "The Two Towers", 2002, "movie", "三军对垒", "demo"),
        CatalogEntry("demo_returnking", "指环王3：王者归来", "The Return of the King", 2003, "movie", "魔戒终章", "demo"),
    ],
    "lord of the rings": [
        CatalogEntry("demo_fellowship", "指环王1：护戒使者", "The Fellowship of the Ring", 2001, "movie", "护戒远征队启程", "demo"),
        CatalogEntry("demo_twotowers", "指环王2：双塔奇兵", "The Two Towers", 2002, "movie", "三军对垒", "demo"),
        CatalogEntry("demo_returnking", "指环王3：王者归来", "The Return of the King", 2003, "movie", "魔戒终章", "demo"),
    ],
}

# 类型关键词 → TMDB genre id
GENRE_MAP = {
    "喜剧": 35, "comedy": 35,
    "动作": 28, "action": 28,
    "科幻": 878, "science fiction": 878, "sci-fi": 878,
    "悬疑": 9648, "mystery": 9648,
    "恐怖": 27, "horror": 27,
    "爱情": 10749, "romance": 10749,
    "动画": 16, "animation": 16,
    "犯罪": 80, "crime": 80,
    "冒险": 12, "adventure": 12,
    "奇幻": 14, "fantasy": 14,
}


def _demo_lookup(scope: str) -> list[CatalogEntry]:
    """在演示片单库里按关键词匹配。"""
    s = scope.strip().lower()
    for key, entries in DEMO_CATALOG.items():
        if key in s or s in key:
            return list(entries)
    # 兜底： scopes 里提到的关键词与片名/简介匹配
    out: list[CatalogEntry] = []
    for entries in DEMO_CATALOG.values():
        for e in entries:
            if any(w in (e.title + e.original_title + e.overview).lower()
                   for w in s.split() if len(w) >= 2):
                out.append(e)
    if out:
        return out[:10]
    # 再兜底：返回全部演示条目（去重）
    seen, all_entries = set(), []
    for entries in DEMO_CATALOG.values():
        for e in entries:
            if e.id not in seen:
                seen.add(e.id)
                all_entries.append(e)
    return all_entries[:12]


TMDB_BASE = "https://api.themoviedb.org/3"


def _tmdb_get(path: str, params: dict) -> dict:
    api_key = settings.tmdb_key()
    params = {**params, "api_key": api_key, "language": settings.tmdb_language()}
    url = f"{TMDB_BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "CineFinder/0.2"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _from_tmdb(scope: str) -> tuple[list[CatalogEntry], str]:
    """用 TMDB 解析条件。返回 (片单, 说明)。"""
    s = scope.strip().lower()

    # 类型条件：discover
    for name, gid in GENRE_MAP.items():
        if name in s:
            data = _tmdb_get("/discover/movie", {"with_genres": gid, "sort_by": "popularity.desc", "page": 1})
            entries = [
                CatalogEntry(
                    f"tmdb_{m['id']}", m.get("title", ""), m.get("original_title", ""),
                    int(m.get("release_date", "0")[:4] or 0) or None, "movie",
                    m.get("overview", ""), "tmdb",
                )
                for m in data.get("results", [])[:12]
            ]
            return entries, f"TMDB 类型「{name}」解析到 {len(entries)} 部"

    # 系列/关键词：search
    data = _tmdb_get("/search/movie", {"query": scope.strip(), "page": 1})
    entries = [
        CatalogEntry(
            f"tmdb_{m['id']}", m.get("title", ""), m.get("original_title", ""),
            int(m.get("release_date", "0")[:4] or 0) or None, "movie",
            m.get("overview", ""), "tmdb",
        )
        for m in data.get("results", [])[:12]
    ]
    return entries, f"TMDB 搜索「{scope}」命中 {len(entries)} 部"


def resolve(scope: str) -> tuple[list[CatalogEntry], str]:
    """解析条件式范围，返回 (片单, 说明)。自动决定用 TMDB 还是演示。"""
    if not scope or not scope.strip():
        return [], "范围为空"
    if settings.tmdb_key():
        try:
            entries, note = _from_tmdb(scope)
            if entries:
                return entries, note
            return _demo_lookup(scope), "TMDB 无结果，已降级到演示片单"
        except Exception as e:  # 网络/key 失效
            return _demo_lookup(scope), f"TMDB 调用失败（{type(e).__name__}），已降级到演示片单"
    entries = _demo_lookup(scope)
    return entries, "未配置 TMDB key，使用内置演示片单（填 config.json 后自动切换真实片库）"
