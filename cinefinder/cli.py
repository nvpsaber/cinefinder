"""命令行入口。

命令：
  import  [字幕文件] --movie 片名 --video 视频路径 [--db PATH]
          （字幕文件可选；不填则自动提取视频里的内嵌字幕轨）
  search  <查询> [--limit N] [--movie-id ID] [--json] [--db PATH]
  clip    --movie-id ID --start 00:01:02.3 --end 00:01:08.5 [选项]
  list    [--db PATH]
  delete  --movie-id ID [--db PATH]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, db as dbmod
from .config import OUTPUT_DIR
from .clipper import ClipSpec, execute
from .embedded import SubtitleError, extract
from .search import Hit, merge_neighbors, search
from .subtitle import format_time, parse_file, parse_time, segment


def _print_hits(conn, hits: list[Hit], as_json: bool = False) -> None:
    if as_json:
        payload = [
            {
                "movie_id": h.movie_id, "title": h.title, "path": h.movie_path,
                "start": round(h.start, 3), "end": round(h.end, 3),
                "start_fmt": format_time(h.start), "end_fmt": format_time(h.end),
                "text": h.text, "source": h.source, "score": h.bm25,
                "evidence": h.evidence,
            }
            for h in hits
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if not hits:
        print("没有命中。换个说法，或先用 list 确认已导入片源。")
        return
    print(f"命中 {len(hits)} 条：")
    for i, h in enumerate(hits, 1):
        print(f"\n[{i}] {h.title}  (movie_id={h.movie_id}, score={h.bm25})")
        print(f"    时间: {format_time(h.start)} --> {format_time(h.end)}  [{h.source}]")
        print(f"    台词: {h.text}")
        print(f"    片源: {h.movie_path}")


def cmd_import(args) -> int:
    subtitle = args.subtitle
    if subtitle:
        if not Path(subtitle).exists():
            print(f"字幕文件不存在: {subtitle}", file=sys.stderr)
            return 2
        source = "外挂字幕"
    else:
        try:
            subtitle, track = extract(args.video)
        except SubtitleError as e:
            print(f"无法自动获取字幕: {e}", file=sys.stderr)
            return 2
        source = f"内嵌字幕轨（{track['codec']}, {track['language'] or '未知语言'}）"
    cues = parse_file(subtitle)
    if not cues:
        print(f"未能从 {subtitle} 解析出字幕，请检查格式。", file=sys.stderr)
        return 2
    for c in cues:
        c.seg = segment(c.text)
    conn = dbmod.connect(args.db)
    mid = dbmod.add_movie(conn, args.movie, args.video, str(Path(subtitle).resolve()))
    n = dbmod.add_cues(conn, mid, cues)
    print(f"已导入《{args.movie}》: {n} 条字幕, movie_id={mid}")
    print(f"  片源: {args.video}")
    print(f"  字幕来源: {source}")
    print(f"  字幕文件: {subtitle}")
    return 0


def cmd_search(args) -> int:
    conn = dbmod.connect(args.db)
    hits = search(conn, args.query, limit=args.limit, movie_id=args.movie_id)
    _print_hits(conn, hits, args.json)
    if args.context and hits and not args.json:
        ctx = merge_neighbors(conn, hits[0])
        print("\n--- 首条命中的上下文 ---")
        for c in ctx["context"]:
            mark = ">>" if abs(c["start"] - hits[0].start) < 1e-6 else "  "
            print(f" {mark} {format_time(c['start'])}  {c['text']}")
    return 0


def cmd_clip(args) -> int:
    conn = dbmod.connect(args.db)
    movie = dbmod.get_movie(conn, args.movie_id)
    if movie is None:
        print(f"未找到 movie_id={args.movie_id}，请先用 list 查看。", file=sys.stderr)
        return 2
    src = args.video or movie["path"]
    spec = ClipSpec(
        source=src,
        start=parse_time(args.start),
        end=parse_time(args.end),
        output=args.output,
        padding=args.padding,
        precise=not args.fast,
    )
    result = execute(spec, ffmpeg=args.ffmpeg, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"ok", "dry-run", "no-ffmpeg"} else 1


def cmd_list(args) -> int:
    conn = dbmod.connect(args.db)
    rows = dbmod.list_movies(conn)
    if not rows:
        print("库为空。用 import 导入字幕。")
        return 0
    print(f"片源 {len(rows)} 部：")
    for r in rows:
        print(f"  [{r['id']}] {r['title']}  ({r['cue_count']} 条字幕)")
        print(f"       {r['path']}")
    return 0


def cmd_delete(args) -> int:
    conn = dbmod.connect(args.db)
    dbmod.delete_movie(conn, args.movie_id)
    print(f"已删除 movie_id={args.movie_id}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cinefinder",
        description="CineFinder — 本地台词检索与自动剪辑（MVP）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python -m cinefinder import sample/demo.srt --movie 测试片 --video /path/to/movie.mp4\n"
            "  python -m cinefinder import --movie 自带字幕片 --video /path/to/movie.mkv  # 自动提取内嵌字幕\n"
            "  python -m cinefinder search '我爱你' --context\n"
            "  python -m cinefinder clip --movie-id 1 --start 00:00:08.380 --end 00:00:12.630 --dry-run\n"
        ),
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--db", default=str(dbmod.DEFAULT_DB), help=f"数据库路径（默认 {dbmod.DEFAULT_DB}）")
    sub = p.add_subparsers(dest="command", required=True)

    i = sub.add_parser("import", help="登记片源并建立字幕索引")
    i.add_argument("subtitle", nargs="?", default=None,
                   help="SRT/VTT 字幕文件（可选；不填则自动提取视频的内嵌字幕轨）")
    i.add_argument("--movie", required=True, help="片名")
    i.add_argument("--video", required=True, help="本地视频路径")
    i.set_defaults(func=cmd_import)

    s = sub.add_parser("search", help="按台词/关键词检索")
    s.add_argument("query", help="查询文本")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--movie-id", type=int, default=None)
    s.add_argument("--context", action="store_true", help="显示首条命中的上下文字幕")
    s.add_argument("--json", action="store_true", help="输出 JSON（便于 Agent 调用）")
    s.set_defaults(func=cmd_search)

    c = sub.add_parser("clip", help="按时间点剪辑")
    c.add_argument("--movie-id", type=int, required=True)
    c.add_argument("--start", required=True, help="入点，如 00:01:02.3 或 62.3")
    c.add_argument("--end", required=True, help="出点")
    c.add_argument("--output", default=str(OUTPUT_DIR / "clip.mp4"))
    c.add_argument("--video", default=None, help="覆盖片源路径")
    c.add_argument("--padding", type=float, default=0.0, help="入出点各外扩秒数")
    c.add_argument("--fast", action="store_true", help="关键帧快速定位（可能差半秒）")
    c.add_argument("--ffmpeg", default=None, help="ffmpeg 可执行文件路径")
    c.add_argument("--dry-run", action="store_true", help="只生成命令，不执行")
    c.set_defaults(func=cmd_clip)

    l = sub.add_parser("list", help="列出已导入片源")
    l.set_defaults(func=cmd_list)

    d = sub.add_parser("delete", help="删除片源及其字幕")
    d.add_argument("--movie-id", type=int, required=True)
    d.set_defaults(func=cmd_delete)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
