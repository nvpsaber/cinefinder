"""本地 Web UI 服务（标准库实现，零第三方依赖）。

启动: python -m cinefinder.server [--port 8765]
浏览器打开: http://127.0.0.1:8765

提供:
  GET  /                 单页界面
  GET  /api/config       默认路径、ffmpeg 状态
  GET  /api/movies       片源列表
  POST /api/import       导入片源 {movie, video, subtitle?}（字幕可选，缺省时自动提取内嵌字幕轨）
  POST /api/probe        探测视频内嵌字幕轨 {video}
  POST /api/search       检索 {query, limit, movie_id}
  POST /api/clip         剪辑 {movie_id, start, end, padding, fast, output}
  POST /api/delete       删除 {movie_id}
  POST /api/browse       浏览目录 {path} -> {dirs, files}
  GET  /api/file         预览文本文件内容 ?path=...
  GET  /api/smart/status 智能模块外部服务状态
  POST /api/smart/resolve 智能解析 {scope, query, top_k?} —— 条件→片单→字幕→语义命中
  POST /api/smart/clip    智能批量剪辑 {items, padding?, fast?}
"""

from __future__ import annotations

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import db as dbmod
from .clipper import ClipSpec, execute, find_ffmpeg
from .config import DEFAULT_DB, OUTPUT_DIR, PROJECT_ROOT, SAMPLE_DIR, WEB_DIR
from .embedded import SubtitleError, extract, probe_tracks
from .search import search
from .subtitle import format_time, parse_file, parse_time, segment
from .smart import settings as smart_settings
from .smart.pipeline import batch_clip, hits_to_json, resolve_query


def _browse(path: str) -> dict:
    """列出目录下的子目录与常见媒体/字幕文件。"""
    p = Path(path).expanduser()
    if not p.exists():
        return {"ok": False, "error": f"路径不存在: {p}", "dirs": [], "files": [], "path": str(p)}
    if not p.is_dir():
        p = p.parent
    try:
        entries = list(p.iterdir())
    except PermissionError:
        return {"ok": False, "error": "无权限访问", "dirs": [], "files": [], "path": str(p)}

    media_ext = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}
    sub_ext = {".srt", ".vtt", ".ass", ".ssa"}
    dirs, files = [], []
    for e in entries:
        try:
            if e.name.startswith("."):
                continue
            if e.is_dir():
                dirs.append({"name": e.name, "path": str(e)})
            elif e.suffix.lower() in media_ext | sub_ext:
                files.append({
                    "name": e.name,
                    "path": str(e),
                    "kind": "video" if e.suffix.lower() in media_ext else "subtitle",
                    "size": e.stat().st_size,
                })
        except OSError:
            continue
    dirs.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    return {"ok": True, "path": str(p), "dirs": dirs, "files": files}


class Handler(BaseHTTPRequestHandler):
    server_version = "CineFinderWeb/0.1"

    def log_message(self, fmt, *args):
        print(f"[web] {fmt % args}")

    # ---------- HTTP helpers ----------
    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _file(self, path: Path) -> None:
        if not path.exists():
            self._json({"ok": False, "error": "文件不存在"}, 404)
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self._send(200, path.read_bytes(), ctype + "; charset=utf-8" if "text" in ctype else ctype)

    # ---------- routes ----------
    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        q = parse_qs(parsed.query)
        route = parsed.path

        if route in ("/", "/index.html"):
            self._file(WEB_DIR / "index.html")
        elif route == "/api/config":
            exe = find_ffmpeg()
            self._json({
                "ok": True,
                "project_root": str(PROJECT_ROOT),
                "output_dir": str(OUTPUT_DIR),
                "sample_dir": str(SAMPLE_DIR),
                "db": str(DEFAULT_DB),
                "ffmpeg": exe,
                "ffmpeg_ok": exe is not None,
            })
        elif route == "/api/movies":
            conn = dbmod.connect(DEFAULT_DB)
            rows = dbmod.list_movies(conn)
            self._json({"ok": True, "movies": [
                {"id": r["id"], "title": r["title"], "path": r["path"],
                 "subtitle": r["subtitle"], "cue_count": r["cue_count"]}
                for r in rows
            ]})
        elif route == "/api/file":
            target = Path(q.get("path", [""])[0])
            try:
                self._file(target)
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 400)
        elif route == "/api/smart/status":
            self._json({"ok": True, **smart_settings.status()})
        else:
            self._json({"ok": False, "error": "Not found"}, 404)

    def do_POST(self):
        route = self.path.split("?")[0]
        body = self._body()

        try:
            if route == "/api/browse":
                self._json(_browse(body.get("path", str(PROJECT_ROOT))))

            elif route == "/api/probe":
                video = body.get("video", "").strip()
                if not video:
                    self._json({"ok": False, "error": "请先选择视频文件"}, 400)
                    return
                try:
                    tracks = probe_tracks(video)
                except SubtitleError as e:
                    self._json({"ok": False, "error": str(e), "tracks": []}, 400)
                    return
                self._json({"ok": True, "tracks": tracks})

            elif route == "/api/import":
                movie = body.get("movie", "").strip()
                video = body.get("video", "").strip()
                subtitle = body.get("subtitle", "").strip()
                if not movie or not video:
                    self._json({"ok": False, "error": "片名和视频路径不能为空"}, 400)
                    return

                sub_source = "external"
                track_info = None
                if subtitle:
                    if not Path(subtitle).exists():
                        self._json({"ok": False, "error": f"字幕文件不存在: {subtitle}"}, 400)
                        return
                else:
                    # 未提供外挂字幕：自动提取视频里的内嵌字幕轨
                    try:
                        subtitle, track_info = extract(video)
                        sub_source = "embedded"
                    except SubtitleError as e:
                        self._json({"ok": False, "error": str(e)}, 400)
                        return

                cues = parse_file(subtitle)
                if not cues:
                    self._json({"ok": False, "error": "未解析出字幕，请检查文件格式或字幕轨内容"}, 400)
                    return
                for c in cues:
                    c.seg = segment(c.text)
                conn = dbmod.connect(DEFAULT_DB)
                mid = dbmod.add_movie(conn, movie, video, str(Path(subtitle).resolve()))
                n = dbmod.add_cues(conn, mid, cues)
                self._json({
                    "ok": True, "movie_id": mid, "count": n, "title": movie,
                    "subtitle": str(Path(subtitle).resolve()),
                    "subtitle_source": sub_source, "track": track_info,
                })

            elif route == "/api/search":
                query = body.get("query", "").strip()
                if not query:
                    self._json({"ok": True, "hits": []})
                    return
                limit = int(body.get("limit", 10))
                mid = body.get("movie_id")
                mid = int(mid) if mid not in (None, "", "all") else None
                conn = dbmod.connect(DEFAULT_DB)
                hits = search(conn, query, limit=limit, movie_id=mid)
                self._json({"ok": True, "hits": [
                    {
                        "movie_id": h.movie_id, "title": h.title, "path": h.movie_path,
                        "start": round(h.start, 3), "end": round(h.end, 3),
                        "start_fmt": format_time(h.start), "end_fmt": format_time(h.end),
                        "text": h.text, "source": h.source, "score": h.bm25,
                        "evidence": h.evidence, "seq": h.seq,
                    }
                    for h in hits
                ]})

            elif route == "/api/clip":
                mid = int(body.get("movie_id"))
                conn = dbmod.connect(DEFAULT_DB)
                movie = dbmod.get_movie(conn, mid)
                if movie is None:
                    self._json({"ok": False, "error": "片源不存在"}, 400)
                    return
                src = body.get("video") or movie["path"]
                start = parse_time(str(body.get("start", "")))
                end = parse_time(str(body.get("end", "")))
                output = body.get("output") or str(OUTPUT_DIR / "clip.mp4")
                spec = ClipSpec(
                    source=src, start=start, end=end, output=output,
                    padding=float(body.get("padding", 0)),
                    precise=not bool(body.get("fast", False)),
                )
                result = execute(spec, ffmpeg=body.get("ffmpeg") or None,
                                 dry_run=bool(body.get("dry_run", False)))
                self._json({"ok": result["status"] in ("ok", "dry-run", "no-ffmpeg"), **result})

            elif route == "/api/delete":
                mid = int(body.get("movie_id"))
                dbmod.delete_movie(dbmod.connect(DEFAULT_DB), mid)
                self._json({"ok": True, "movie_id": mid})

            elif route == "/api/smart/resolve":
                scope = body.get("scope", "").strip()
                query = body.get("query", "").strip()
                if not scope:
                    self._json({"ok": False, "error": "请填写查找范围"}, 400)
                    return
                top_k = int(body.get("top_k", 8))
                result = resolve_query(scope, query, top_k=top_k)
                self._json(hits_to_json(result))

            elif route == "/api/smart/clip":
                items = body.get("items", [])
                if not items:
                    self._json({"ok": False, "error": "没有待剪辑的片段"}, 400)
                    return
                results = batch_clip(
                    items,
                    padding=float(body.get("padding", 0.3)),
                    fast=bool(body.get("fast", False)),
                    ffmpeg=body.get("ffmpeg") or None,
                    dry_run=bool(body.get("dry_run", False)),
                )
                self._json({"ok": True, "results": results})

            else:
                self._json({"ok": False, "error": "Not found"}, 404)
        except Exception as e:
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="CineFinder 本地 Web UI")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1")
    args = p.parse_args(argv)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"CineFinder Web UI: http://{args.host}:{args.port}")
    print(f"项目根目录: {PROJECT_ROOT}")
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
