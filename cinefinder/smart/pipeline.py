"""编排层：把八步链路串起来，供 API/界面调用。"""

from __future__ import annotations

from pathlib import Path

from ..subtitle import format_time
from ..clipper import ClipSpec, execute, probe_duration
from ..config import CLIP_DIR
from . import catalog, indexer, subtitles
from .models import ResolveResult, SegmentHit


def resolve_query(scope: str, query: str, top_k: int = 8) -> ResolveResult:
    """步骤①~⑥：条件范围 → 片单 → 字幕 → 语义索引 → 检索命中。"""
    result = ResolveResult(query=query, scope=scope)

    # ①② 条件 → 片单
    entries, note = catalog.resolve(scope)
    result.entries = entries
    result.notes.append(note)

    # ③ 字幕
    docs, skip_notes = subtitles.fetch_all(entries)
    result.docs = docs
    result.notes.extend(skip_notes)

    # ④ 索引
    n, vec_mode = indexer.build_index(docs)
    result.notes.append(f"建立 {n} 个语义片段（向量方式：{vec_mode}）")

    # ⑤⑥ 语义检索
    if query.strip():
        result.hits = indexer.search(query, top_k=top_k)
        if not result.hits:
            result.notes.append("语义检索无命中，换个说法试试")
    return result


def hits_to_json(result: ResolveResult) -> dict:
    """把解析结果转成界面友好的 JSON。"""
    return {
        "ok": True,
        "scope": result.scope,
        "query": result.query,
        "notes": result.notes,
        "entries": [
            {"id": e.id, "title": e.title, "year": e.year, "kind": e.kind,
             "source": e.source, "overview": e.overview}
            for e in result.entries
        ],
        "docs": [
            {"id": d.entry.id, "title": d.entry.title, "cues": len(d.cues),
             "source": d.source, "note": d.note}
            for d in result.docs
        ],
        "hits": [
            {
                "entry_id": h.segment.entry_id,
                "title": h.segment.title,
                "kind": h.segment.kind,
                "start": round(h.segment.start, 3),
                "end": round(h.segment.end, 3),
                "start_fmt": format_time(h.segment.start),
                "end_fmt": format_time(h.segment.end),
                "text": h.segment.text,
                "score": round(h.score, 4),
            }
            for h in result.hits
        ],
    }


def batch_clip(items: list[dict], padding: float = 0.3, fast: bool = False,
               ffmpeg: str | None = None, dry_run: bool = False) -> list[dict]:
    """步骤⑦⑧：按命中片段批量剪辑。

    items: [{entry_id, title, video, start, end}, ...]
    video 为用户关联的本地片源路径。
    """
    results = []
    for i, item in enumerate(items, 1):
        src = item.get("video", "")
        if not src:
            results.append({"ok": False, "title": item.get("title", ""),
                            "error": "未关联本地片源"})
            continue
        title = item.get("title", f"片段{i}")
        safe = "".join(c for c in title if c not in '\\/:*?"<>|')[:30]
        out = str(CLIP_DIR / f"{i:02d}_{safe}.mp4")
        start, end = float(item["start"]), float(item["end"])

        # 真实剪辑前校验：时间点是否超出片源时长，避免产生空文件还报"成功"
        if not dry_run and Path(src).exists():
            src_dur = probe_duration(src, ffmpeg)
            if src_dur is not None and start >= src_dur:
                results.append({
                    "ok": False, "title": title,
                    "error": f"时间点 {start:.0f}s 超出片源时长 {src_dur:.0f}s，"
                             f"请确认关联的是正确影片（命中时间来自字幕，须与本地片源版本一致）",
                    "status": "out-of-range",
                })
                continue

        spec = ClipSpec(
            source=src, start=start, end=end,
            output=out, padding=padding, precise=not fast,
        )
        try:
            r = execute(spec, ffmpeg=ffmpeg, dry_run=dry_run)
            results.append({"ok": r["status"] in ("ok", "dry-run", "no-ffmpeg"),
                            "title": title, "output": out,
                            "duration": r.get("duration"), "status": r["status"],
                            "command": r.get("command", "")})
        except Exception as e:
            results.append({"ok": False, "title": title, "error": f"{type(e).__name__}: {e}"})
    return results
