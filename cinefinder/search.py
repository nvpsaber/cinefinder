"""检索层（MVP）：FTS5 关键词召回 + 相邻字幕合并。

模式 A 的核心：输入台词/关键词 -> 命中字幕行 -> 输出电影、时间点、置信线索。
V1 会在此层加入向量召回与 RRF 融合，接口保持不变。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .subtitle import build_query, segment


@dataclass
class Hit:
    movie_id: int
    title: str
    movie_path: str
    cue_id: int
    seq: int
    start: float
    end: float
    text: str
    source: str
    bm25: float

    @property
    def evidence(self) -> str:
        return "keyword"


def search(conn: sqlite3.Connection, query: str, limit: int = 10,
           movie_id: int | None = None) -> list[Hit]:
    """按台词检索，返回按相关度排序的命中列表。"""
    match = build_query(query)
    sql = """
        SELECT c.id AS cue_id, c.seq, c.start, c.end, c.text, c.source,
               m.id AS movie_id, m.title, m.path AS movie_path,
               bm25(cues_fts) AS score
        FROM cues_fts
        JOIN cues c ON c.id = cues_fts.rowid
        JOIN movies m ON m.id = c.movie_id
        WHERE cues_fts MATCH ?
    """
    params: list = [match]
    if movie_id is not None:
        sql += " AND m.id = ?"
        params.append(movie_id)
    sql += " ORDER BY score ASC LIMIT ?"
    params.append(limit)

    hits: list[Hit] = []
    for row in conn.execute(sql, params):
        # bm25 越小越相关，转成正的展示分
        hits.append(Hit(
            movie_id=row["movie_id"],
            title=row["title"],
            movie_path=row["movie_path"],
            cue_id=row["cue_id"],
            seq=row["seq"],
            start=row["start"],
            end=row["end"],
            text=row["text"],
            source=row["source"],
            bm25=round(-float(row["score"]), 4),
        ))
    return hits


def merge_neighbors(conn: sqlite3.Connection, hit: Hit, span: int = 1) -> dict:
    """取命中行前后各 span 条字幕，帮助人工判断上下文与精确入出点。"""
    rows = conn.execute(
        "SELECT start, end, text FROM cues "
        "WHERE movie_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
        (hit.movie_id, max(1, hit.seq - span), hit.seq + span),
    ).fetchall()
    return {
        "movie": hit.title,
        "start": hit.start,
        "end": hit.end,
        "context": [{"start": r["start"], "end": r["end"], "text": r["text"]} for r in rows],
    }
