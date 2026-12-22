"""存储层：SQLite + FTS5 全文索引。

MVP 只建两张表：movies（片源）与 cues（字幕行 + 检索文本）。
FTS5 用外部内容表 + 触发器维护，保证增删改自动同步索引。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import DEFAULT_DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS movies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    path        TEXT NOT NULL,
    subtitle    TEXT,
    created_at  TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS cues (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id    INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    start       REAL NOT NULL,
    end         REAL NOT NULL,
    text        TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'srt',
    seg         TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS cues_fts USING fts5(
    seg,
    content='cues',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS cues_ai AFTER INSERT ON cues BEGIN
    INSERT INTO cues_fts(rowid, seg) VALUES (new.id, new.seg);
END;
CREATE TRIGGER IF NOT EXISTS cues_ad AFTER DELETE ON cues BEGIN
    INSERT INTO cues_fts(cues_fts, rowid, seg) VALUES ('delete', old.id, old.seg);
END;
CREATE TRIGGER IF NOT EXISTS cues_au AFTER UPDATE ON cues BEGIN
    INSERT INTO cues_fts(cues_fts, rowid, seg) VALUES ('delete', old.id, old.seg);
    INSERT INTO cues_fts(rowid, seg) VALUES (new.id, new.seg);
END;

CREATE INDEX IF NOT EXISTS idx_cues_movie ON cues(movie_id);
"""


def connect(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    p = Path(db_path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def add_movie(conn: sqlite3.Connection, title: str, path: str, subtitle: str | None = None) -> int:
    """新增一部片源，返回 movie_id。"""
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO movies(title, path, subtitle) VALUES (?, ?, ?)",
            (title, str(path), subtitle),
        )
        return int(cur.lastrowid)


def add_cues(conn: sqlite3.Connection, movie_id: int, cues: list) -> int:
    """批量写入字幕行，返回写入条数。"""
    rows = [
        (movie_id, c.index, c.start, c.end, c.text, c.source, c.seg if hasattr(c, "seg") else "")
        for c in cues
    ]
    with transaction(conn):
        conn.executemany(
            "INSERT INTO cues(movie_id, seq, start, end, text, source, seg) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
    return len(rows)


def list_movies(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT m.*, (SELECT COUNT(*) FROM cues c WHERE c.movie_id=m.id) AS cue_count "
        "FROM movies m ORDER BY m.id"
    ).fetchall()


def get_movie(conn: sqlite3.Connection, movie_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM movies WHERE id=?", (movie_id,)).fetchone()


def delete_movie(conn: sqlite3.Connection, movie_id: int) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM movies WHERE id=?", (movie_id,))


def rebuild_index(conn: sqlite3.Connection) -> None:
    """用当前 cues 表重建 FTS 索引（修复索引漂移）。"""
    with transaction(conn):
        conn.execute("INSERT INTO cues_fts(cues_fts) VALUES ('rebuild')")
