"""语义切段与检索。

把每部片的字幕按时间窗口合并成片段（segment），向量化后存 SQLite；
检索时把用户描述/歌词向量化，与所有片段做余弦相似度排序，
命中即返回「片名 + 时间段 + 台词」，这就是关联本地片源与剪辑的依据。
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import db as dbmod
from ..config import SMART_DB
from . import embedding
from .models import Segment, SegmentHit, SubtitleDoc

SCHEMA = """
CREATE TABLE IF NOT EXISTS segments (
    id          TEXT PRIMARY KEY,
    entry_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    kind        TEXT,
    start       REAL NOT NULL,
    end         REAL NOT NULL,
    text        TEXT NOT NULL,
    vector      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seg_entry ON segments(entry_id);
"""


def _connect():
    Path(SMART_DB).parent.mkdir(parents=True, exist_ok=True)
    conn = dbmod.sqlite3.connect(SMART_DB)
    conn.row_factory = dbmod.sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def make_segments(doc: SubtitleDoc, window: float = 20.0) -> list[Segment]:
    """把字幕按时间窗口合并成片段。同一窗口内的台词拼成一段。"""
    cues = sorted(doc.cues, key=lambda c: c.start)
    segments: list[Segment] = []
    bucket: list = []
    bucket_start = 0.0

    def flush():
        if not bucket:
            return
        text = " ".join(c.text.strip() for c in bucket if c.text.strip())
        if text:
            segments.append(Segment(
                id=f"{doc.entry.id}_s{len(segments)}",
                entry_id=doc.entry.id, title=doc.entry.title,
                kind=doc.entry.kind, start=bucket_start,
                end=bucket[-1].end, text=text,
            ))

    for c in cues:
        if not bucket:
            bucket_start = c.start
        elif c.start - bucket_start >= window:
            flush()
            bucket = []
            bucket_start = c.start
        bucket.append(c)
    flush()
    return segments


def build_index(docs: list[SubtitleDoc]) -> tuple[int, str]:
    """重建片段索引。返回 (片段数, 向量方式)。"""
    all_segments: list[Segment] = []
    for doc in docs:
        all_segments.extend(make_segments(doc))
    if not all_segments:
        return 0, embedding.mode()
    vectors, vec_mode = embedding.embed([s.text for s in all_segments])
    for seg, vec in zip(all_segments, vectors):
        seg.vector = vec
    conn = _connect()
    with conn:
        conn.execute("DELETE FROM segments")  # 每次重建，简单可靠
        conn.executemany(
            "INSERT INTO segments(id,entry_id,title,kind,start,end,text,vector) VALUES(?,?,?,?,?,?,?,?)",
            [(s.id, s.entry_id, s.title, s.kind, s.start, s.end, s.text,
              json.dumps(s.vector)) for s in all_segments],
        )
    conn.close()
    return len(all_segments), vec_mode


def _load_segments() -> list[Segment]:
    conn = _connect()
    rows = conn.execute("SELECT * FROM segments").fetchall()
    conn.close()
    return [
        Segment(
            id=r["id"], entry_id=r["entry_id"], title=r["title"], kind=r["kind"],
            start=r["start"], end=r["end"], text=r["text"],
            vector=json.loads(r["vector"]),
        )
        for r in rows
    ]


def search(query: str, top_k: int = 8) -> list[SegmentHit]:
    """语义检索：返回与描述/歌词最相关的片段。"""
    segments = _load_segments()
    if not segments:
        return []
    qvec, _ = embedding.embed([query])
    q = qvec[0]
    hits = [SegmentHit(segment=s, score=embedding.cosine(q, s.vector)) for s in segments]
    hits = [h for h in hits if h.score > 0.01]
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:top_k]


def clear_index() -> None:
    conn = _connect()
    with conn:
        conn.execute("DELETE FROM segments")
    conn.close()
