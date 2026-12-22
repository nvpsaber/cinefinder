"""剪辑执行层（MVP）：调用 ffmpeg 按时间点切片。

两档精度：
  - fast： -ss 放在 -i 前，关键帧定位，秒级快，可能差半秒
  - precise：-ss 放在 -i 后，解码到精确帧，慢但准
默认 precise。支持 padding（入出点各外扩）与 --dry-run（只打印命令不执行）。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .subtitle import format_time


@dataclass
class ClipSpec:
    source: str
    start: float
    end: float
    output: str
    padding: float = 0.0
    precise: bool = True
    preset: str = "fast"
    extra: list[str] = field(default_factory=list)

    def resolved(self) -> tuple[float, float]:
        s = max(0.0, self.start - self.padding)
        e = self.end + self.padding
        if e <= s:
            raise ValueError(f"无效时间区间: start={self.start}, end={self.end}, padding={self.padding}")
        return s, e

    def duration(self) -> float:
        s, e = self.resolved()
        return e - s


def find_ffmpeg(explicit: str | None = None) -> str | None:
    """按 显式路径 -> PATH -> 常见安装位置 的顺序探测 ffmpeg。"""
    if explicit:
        return explicit if Path(explicit).exists() else None
    found = shutil.which("ffmpeg")
    if found:
        return found
    # 常见 scoop / chocolatey / 手动安装位置
    candidates = [
        Path("D:/Programs/ffmpeg-9.1-essentials_build/bin/ffmpeg.exe"),
        Path.home() / "scoop" / "apps" / "ffmpeg" / "current" / "bin" / "ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/ProgramData/chocolatey/bin/ffmpeg.exe"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def build_command(spec: ClipSpec, ffmpeg: str = "ffmpeg") -> list[str]:
    """生成 ffmpeg 命令（不含 shell，可直接 subprocess 执行）。"""
    s, _ = spec.resolved()
    dur = spec.duration()
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if not spec.precise:
        cmd += ["-ss", format_time(s)]
    cmd += ["-i", spec.source]
    if spec.precise:
        cmd += ["-ss", format_time(s)]
    cmd += ["-t", f"{dur:.3f}"]
    # 先尝试流拷贝；若需精确帧则用 libx264 重编码
    if spec.precise:
        cmd += ["-c:v", "libx264", "-preset", spec.preset, "-crf", "18",
                "-c:a", "aac", "-b:a", "160k"]
    else:
        cmd += ["-c", "copy"]
    cmd += spec.extra
    cmd += [spec.output]
    return cmd


def execute(spec: ClipSpec, ffmpeg: str | None = None, dry_run: bool = False) -> dict:
    """执行剪辑或仅打印命令。返回结构化结果。"""
    exe = find_ffmpeg(ffmpeg)
    cmd = build_command(spec, exe or "ffmpeg")

    if dry_run or exe is None:
        return {
            "status": "dry-run" if exe else "no-ffmpeg",
            "command": " ".join(_quote(c) for c in cmd),
            "start": spec.resolved()[0],
            "end": spec.resolved()[1],
            "duration": spec.duration(),
            "output": spec.output,
            "note": "" if exe else "未找到 ffmpeg，仅生成命令；安装后可用 --ffmpeg 指定路径",
        }

    # 真正执行时才要求片源可读
    if not Path(spec.source).exists():
        raise FileNotFoundError(f"片源不存在: {spec.source}")
    Path(spec.output).parent.mkdir(parents=True, exist_ok=True)

    result = subprocess.run(cmd, capture_output=True, text=True)
    return {
        "status": "ok" if result.returncode == 0 else "error",
        "command": " ".join(_quote(c) for c in cmd),
        "start": spec.resolved()[0],
        "end": spec.resolved()[1],
        "duration": spec.duration(),
        "output": spec.output,
        "returncode": result.returncode,
        "stderr": result.stderr[-500:],
    }


def probe_duration(source: str, ffmpeg: str | None = None) -> float | None:
    """用 ffprobe 读取片源时长（秒）。失败返回 None。"""
    exe = Path(ffmpeg).with_name("ffprobe.exe" if Path(ffmpeg).suffix.lower() == ".exe" else "ffprobe") if ffmpeg else None
    if exe is None or not Path(exe).exists():
        from shutil import which
        found = which("ffprobe")
        if found:
            exe = found
        else:
            base = Path("D:/Programs/ffmpeg-9.1-essentials_build/bin/ffprobe.exe")
            exe = str(base) if base.exists() else None
    if not exe:
        return None
    import subprocess
    try:
        r = subprocess.run(
            [str(exe), "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", source],
            capture_output=True, text=True, timeout=15,
        )
        return float(r.stdout.strip()) if r.stdout.strip() not in ("", "N/A") else None
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def _quote(s: str) -> str:
    """仅在含空格时加引号，便于用户复制到终端。"""
    return f'"{s}"' if " " in s and not s.startswith('"') else s
