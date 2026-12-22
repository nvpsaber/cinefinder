"""片单字幕获取：联网下载 provider + 演示字幕降级。

有字幕源 key 时走 OpenSubtitles 等真实 API；否则用内置演示字幕（带时间轴），
保证"条件→片单→字幕→语义检索→时间点"整条链可跑通。
每部片下载/降级的结果都会被记录，下不到的片子跳过并说明原因。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

from ..subtitle import parse_srt
from . import settings
from .models import CatalogEntry, SubtitleDoc

# 内置演示字幕（SRT 文本，带时间轴）。台词均为影片经典台词，便于语义检索演示。
DEMO_SUBTITLES: dict[str, str] = {
    "demo_ironman": """1
00:00:31,000 --> 00:00:34,500
Genius, billionaire, playboy, philanthropist.

2
00:01:02,000 --> 00:01:05,000
天才，亿万富翁，花花公子，慈善家。

3
00:05:12,000 --> 00:05:15,000
I am Iron Man.

4
00:05:12,000 --> 00:05:15,000
我是钢铁侠。

5
00:07:40,000 --> 00:07:44,000
If you can't do 100%, don't do it at all.

6
00:12:03,000 --> 00:12:06,000
有时候，你得先相信自己，别人才会相信你。

7
00:18:20,000 --> 00:18:24,000
It doesn't mean anything to lose if you never give up.
""",
    "demo_avengers": """1
00:00:45,000 --> 00:00:48,000
Avengers, assemble!

2
00:00:45,000 --> 00:00:48,000
复仇者，集结！

3
00:03:10,000 --> 00:03:13,000
We don't need to win the war, we just need to survive it.

4
00:08:22,000 --> 00:08:25,000
不管付出什么代价，我们都要赢。

5
00:14:05,000 --> 00:14:08,000
I can do this all day.

6
00:14:05,000 --> 00:14:08,000
我能这样打一整天。

7
00:21:30,000 --> 00:21:34,000
There's only one way to end this.
""",
    "demo_endgame": """1
00:01:15,000 --> 00:01:18,000
Whatever it takes.

2
00:01:15,000 --> 00:01:18,000
不惜一切代价。

3
00:06:40,000 --> 00:06:44,000
I am Iron Man.

4
00:06:40,000 --> 00:06:44,000
我是钢铁侠。

5
00:11:22,000 --> 00:11:26,000
You missed the infinity war.

6
00:18:03,000 --> 00:18:07,000
I can do this all day.

7
00:25:10,000 --> 00:25:14,000
We're all gonna die, but we'll do it together.

8
00:28:45,000 --> 00:28:49,000
现在，是终结的时刻了。
""",
    "demo_dachaosheng": """1
00:02:10,000 --> 00:02:16,000
曾经有一份真诚的爱情放在我面前，我没有珍惜。

2
00:02:17,000 --> 00:02:22,000
等我失去的时候我才后悔莫及，人世间最痛苦的事莫过于此。

3
00:02:23,000 --> 00:02:28,000
如果上天能够给我一个再来一次的机会，我会对那个女孩子说三个字：我爱你。

4
00:02:29,000 --> 00:02:34,000
如果非要在这份爱上加上一个期限，我希望是……一万年！

5
00:10:05,000 --> 00:10:09,000
我的意中人是个盖世英雄，有一天他会踩着七色云彩来娶我。

6
00:15:33,000 --> 00:15:37,000
我爱你，一万年。
""",
    "demo_bumen": """1
00:01:20,000 --> 00:01:24,000
A hotel doesn't collapse because of one missing guest.

2
00:04:15,000 --> 00:04:19,000
世界会变得更美好，如果人们懂得互相尊重。

3
00:09:02,000 --> 00:09:06,000
There are still faint glimmers of civilization left in this barbaric slaughterhouse.

4
00:13:40,000 --> 00:13:44,000
在这个野蛮的屠宰场里，仍有一丝文明的微光。

5
00:20:11,000 --> 00:20:15,000
Life is a series of isolations.
""",
    "demo_fellowship": """1
00:03:20,000 --> 00:03:24,000
One ring to rule them all.

2
00:03:20,000 --> 00:03:24,000
一枚魔戒统治一切。

3
00:07:15,000 --> 00:07:19,000
You shall not pass!

4
00:07:15,000 --> 00:07:19,000
你不能通过！

5
00:12:30,000 --> 00:12:34,000
I will take the ring to Mordor.

6
00:12:30,000 --> 00:12:34,000
我要把魔戒送到末日火山。

7
00:19:45,000 --> 00:19:49,000
My precious...

8
00:19:45,000 --> 00:19:49,000
我的宝贝……
""",
    "demo_twotowers": """1
00:02:50,000 --> 00:02:54,000
My precious!

2
00:05:10,000 --> 00:05:14,000
我的宝贝！

3
00:10:22,000 --> 00:10:26,000
We must destroy the ring.

4
00:15:40,000 --> 00:15:44,000
我们必须销毁魔戒。

5
00:22:05,000 --> 00:22:09,000
I can't carry it for you, but I can carry you.

6
00:22:05,000 --> 00:22:09,000
我替不了你背负它，但我可以背着你走。
""",
    "demo_returnking": """1
00:04:30,000 --> 00:04:34,000
The ring is destroyed.

2
00:04:30,000 --> 00:04:34,000
魔戒被销毁了。

3
00:09:15,000 --> 00:09:19,000
My king.

4
00:09:15,000 --> 00:09:19,000
我的国王。

5
00:16:20,000 --> 00:16:24,000
For Frodo.

6
00:16:20,000 --> 00:16:24,000
为了弗罗多。

7
00:25:00,000 --> 00:25:04,000
终于，我回来了。
""",
}


def _cache_path(entry: CatalogEntry) -> Path:
    from ..config import SUBTITLE_CACHE
    lang = "zh"
    return SUBTITLE_CACHE / f"{entry.id}_{lang}.srt"


def _fetch_remote(entry: CatalogEntry) -> tuple[str, str]:
    """OpenSubtitles 联网下载（框架实现）。返回 (srt_text, note)。"""
    api_key = settings.subtitle_key()
    if not api_key:
        return "", "未配置字幕源 key"
    # OpenSubtitles REST API：先登录取 token，再按 imdb/title 搜索并下载。
    # 这里实现请求骨架；key 到位后按官方文档补全 token 与文件下载链接。
    base = "https://api.opensubtitles.com/api/v1"
    headers = {
        "Api-Key": api_key,
        "User-Agent": settings.get("subtitle", "user_agent", "CineFinder/0.2"),
        "Content-Type": "application/json",
    }
    try:
        query = entry.original_title or entry.title
        url = f"{base}/subtitles?query={urllib.parse.quote(query)}&languages=zh"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not data.get("data"):
            return "", "字幕源无匹配结果"
        # 真实下载需 POST /download 拿 link 再 GET；key 到位后在此补全。
        return "", "字幕源已连通，下载流程待 key 到位后启用"
    except Exception as e:
        return "", f"字幕源调用失败: {type(e).__name__}"


def fetch(entry: CatalogEntry) -> SubtitleDoc:
    """为一部片获取字幕：优先联网，失败/未配置则用演示字幕。"""
    srt_text, remote_note = _fetch_remote(entry)
    note = ""
    if srt_text:
        cues = parse_srt(srt_text)
        source = "remote"
        Path(_cache_path(entry)).write_text(srt_text, encoding="utf-8")
    else:
        srt_text = DEMO_SUBTITLES.get(entry.id, "")
        if not srt_text:
            return SubtitleDoc(entry, [], source="none",
                               note=f"跳过：无字幕（{remote_note}）")
        cues = parse_srt(srt_text)
        source = "demo"
        note = "演示字幕" + (f"（联网降级：{remote_note}）" if remote_note else "")
    return SubtitleDoc(entry, cues, language="zh", source=source, note=note)


def fetch_all(entries: list[CatalogEntry]) -> tuple[list[SubtitleDoc], list[str]]:
    """批量获取，返回 (有字幕的文档列表, 跳过说明列表)。"""
    docs, notes = [], []
    for e in entries:
        doc = fetch(e)
        if doc.cues:
            docs.append(doc)
        else:
            notes.append(doc.note)
    return docs, notes
