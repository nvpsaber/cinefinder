"""全局路径配置。

所有默认路径都锚定到本项目根目录（D:\\Workspace\\WorkBuddy\\cinefinder），
不再写入 C 盘用户目录。可用环境变量 CF_HOME 覆盖。
"""

from __future__ import annotations

import os
from pathlib import Path

# 项目根目录 = 本文件所在包的父目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 允许用环境变量覆盖根目录
_root_override = os.environ.get("CF_HOME")
if _root_override:
    PROJECT_ROOT = Path(_root_override).expanduser().resolve()

DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"
SAMPLE_DIR = PROJECT_ROOT / "sample"
WEB_DIR = PROJECT_ROOT / "web"

DEFAULT_DB = DATA_DIR / "index.sqlite3"

# 智能找片段模块（V2）：片单、字幕缓存、向量索引、片段输出
SMART_DIR = DATA_DIR / "smart"
SMART_DB = SMART_DIR / "smart.sqlite3"
SUBTITLE_CACHE = SMART_DIR / "subtitles"
CLIP_DIR = OUTPUT_DIR / "smart_clips"
CONFIG_FILE = PROJECT_ROOT / "config.json"

for _d in (DATA_DIR, OUTPUT_DIR, SMART_DIR, SUBTITLE_CACHE, CLIP_DIR):
    _d.mkdir(parents=True, exist_ok=True)
