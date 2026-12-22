"""内嵌字幕轨探测与提取。

很多视频（尤其 MKV）自带字幕轨，无需外挂 SRT 文件。
本模块用 ffprobe 列出字幕轨、用 ffmpeg 提取为 SRT，供已有检索链路直接使用。

注意：这里只处理「软字幕轨」。如果字幕被烧录进画面（硬字幕），
ffprobe 找不到字幕轨，此时会给出明确提示，引导用户提供外挂字幕
或后续接入 OCR。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from .clipper import find_ffmpeg
from .config import DATA_DIR

# ASS/SSA 样式标签、HTML 标签、SRT 位置标记
_STYLE_RE = re.compile(r"\{\\[^}]*\}|<\/?[a-zA-Z][^>]*>")
_LANG_PRIORITY = {"chi": 0, "zho": 0, "cmn": 0, "zh": 0, "eng": 1, "en": 1}


class SubtitleError(RuntimeError):
    """字幕提取失败（含无字幕轨的硬字幕情况）。"""


def find_ffprobe(explicit: str | None = None) -> str | None:
    """定位 ffprobe：显式路径 -> ffmpeg 同目录 -> PATH -> 常见位置。"""
    if explicit and Path(explicit).exists():
        return explicit
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe.exe" if Path(ffmpeg).suffix.lower() == ".exe" else "ffprobe")
        if sibling.exists():
            return str(sibling)
    found = shutil.which("ffprobe")
    if found:
        return found
    for candidate in (
        Path("D:/Programs/ffmpeg-9.1-essentials_build/bin/ffprobe.exe"),
        Path.home() / "scoop" / "apps" / "ffmpeg" / "current" / "bin" / "ffprobe.exe",
    ):
        if candidate.exists():
            return str(candidate)
    return None


def probe_tracks(video: str | Path, ffprobe: str | None = None) -> list[dict]:
    """列出视频中的字幕轨。

    返回的每项：{index, codec, language, title, is_text}
    is_text 表示该字幕轨可被提取为文本（subrip/ass/mov_text 等）。
    """
    video = Path(video)
    if not video.exists():
        raise SubtitleError(f"视频文件不存在: {video}")
    exe = ffprobe or find_ffprobe()
    if not exe:
        raise SubtitleError("未找到 ffprobe，无法探测内嵌字幕轨")

    cmd = [
        exe, "-v", "error", "-select_streams", "s",
        "-show_entries", "stream=index,codec_name:stream_tags=language,title",
        "-of", "json", str(video),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SubtitleError(f"ffprobe 探测失败: {proc.stderr.strip()[:200]}")

    try:
        streams = json.loads(proc.stdout or "{}").get("streams", [])
    except json.JSONDecodeError as exc:
        raise SubtitleError(f"ffprobe 输出解析失败: {exc}") from exc

    text_codecs = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
    tracks: list[dict] = []
    for s in streams:
        tags = s.get("tags", {}) or {}
        tracks.append({
            "index": int(s.get("index", 0)),
            "codec": s.get("codec_name", ""),
            "language": tags.get("language", ""),
            "title": tags.get("title", ""),
            "is_text": s.get("codec_name", "") in text_codecs,
        })
    return tracks


def pick_track(tracks: list[dict]) -> dict | None:
    """优先选中文字幕轨，其次是其他可提取的文本轨。"""
    usable = [t for t in tracks if t["is_text"]]
    if not usable:
        return None
    usable.sort(key=lambda t: _LANG_PRIORITY.get(t["language"].lower(), 9))
    return usable[0]


def clean_text(text: str) -> str:
    """去掉字幕中的 ASS/HTML 样式标记，避免污染检索文本。"""
    return _STYLE_RE.sub("", text).strip()


def extract(
    video: str | Path,
    ffmpeg: str | None = None,
    out_dir: str | Path | None = None,
    track: dict | None = None,
) -> tuple[str, dict]:
    """把视频中的内嵌字幕轨提取为 SRT 文件。

    返回 (srt_path, track_info)。若没有可提取的字幕轨，抛 SubtitleError。
    """
    video = Path(video)
    tracks = probe_tracks(video)
    chosen = track or pick_track(tracks)
    if chosen is None:
        if tracks:
            raise SubtitleError(
                f"检测到 {len(tracks)} 条字幕轨，但均为图片格式（如 PGS/DVD 字幕），"
                "无法转成文本。请提供外挂 SRT/VTT 字幕，或接入 OCR。"
            )
        raise SubtitleError(
            "该视频没有内嵌字幕轨——字幕很可能是烧录在画面里的硬字幕。"
            "请提供外挂 SRT/VTT 字幕文件；硬字幕需后续接入 OCR 才能检索。"
        )

    exe = ffmpeg or find_ffmpeg()
    if not exe:
        raise SubtitleError("未找到 ffmpeg，无法提取字幕轨")

    out_dir = Path(out_dir) if out_dir else DATA_DIR / "extracted"
    out_dir.mkdir(parents=True, exist_ok=True)
    lang = chosen["language"] or "und"
    out_file = out_dir / f"{video.stem}_{lang}_{chosen['index']}.srt"

    cmd = [
        exe, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video), "-map", f"0:{chosen['index']}",
        "-c:s", "srt", "-f", "srt", str(out_file),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_file.exists():
        raise SubtitleError(f"ffmpeg 提取字幕失败: {proc.stderr.strip()[:200]}")

    # 清理样式标记（如 mov_text 的 <i>、ASS 的 {\an8}）
    try:
        raw = out_file.read_text(encoding="utf-8-sig", errors="replace")
        cleaned = clean_text(raw)
        if cleaned != raw:
            out_file.write_text(cleaned, encoding="utf-8")
    except OSError:
        pass

    return str(out_file), chosen
