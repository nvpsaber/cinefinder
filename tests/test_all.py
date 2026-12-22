"""原型自测：解析 -> 入库 -> 检索 -> 剪辑命令。用临时库隔离，不污染真实索引。"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cinefinder import db as dbmod
from cinefinder.clipper import ClipSpec, build_command, execute
from cinefinder.embedded import SubtitleError, extract, pick_track, probe_tracks
from cinefinder.search import search
from cinefinder.subtitle import format_time, parse_file, parse_time, segment

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample" / "demo.srt"


class TestSubtitle(unittest.TestCase):
    def test_parse_srt(self):
        cues = parse_file(SAMPLE)
        self.assertEqual(len(cues), 7)
        self.assertAlmostEqual(cues[0].start, 1.0)
        self.assertAlmostEqual(cues[2].start, 8.38)
        self.assertAlmostEqual(cues[2].end, 12.63)

    def test_parse_time(self):
        self.assertAlmostEqual(parse_time("00:01:02,345"), 62.345)
        self.assertAlmostEqual(parse_time("01:02.500"), 62.5)

    def test_format_time(self):
        self.assertEqual(format_time(62.345), "00:01:02.345")

    def test_segment(self):
        self.assertEqual(segment("我爱你 I love you"), "我 爱 你 i love you")


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.sqlite3"
        self.conn = dbmod.connect(self.db)
        cues = parse_file(SAMPLE)
        for c in cues:
            c.seg = segment(c.text)
        self.mid = dbmod.add_movie(self.conn, "测试片", "/fake/movie.mp4")
        self.count = dbmod.add_cues(self.conn, self.mid, cues)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_ingest(self):
        self.assertEqual(self.count, 7)
        self.assertEqual(len(dbmod.list_movies(self.conn)), 1)

    def test_search_chinese(self):
        # 中文按单字切分 + OR 召回；样例中「礼物」只出现在第 7 行
        hits = search(self.conn, "礼物")
        self.assertTrue(hits)
        self.assertIn("礼物", hits[0].text)
        # 多字查询按 OR 召回，含任一字的行都会命中
        broad = search(self.conn, "你有没有想过")
        self.assertTrue(any("你" in h.text for h in broad))

    def test_search_exact_line(self):
        hits = search(self.conn, "Te quiero")
        self.assertTrue(hits)
        self.assertAlmostEqual(hits[0].start, 8.38)

    def test_search_english(self):
        hits = search(self.conn, "wide shot")
        self.assertTrue(hits)
        self.assertIn("wide shot", hits[0].text.lower())

    def test_clip_dry_run(self):
        spec = ClipSpec("/fake/movie.mp4", 8.38, 12.63, str(Path(self.tmp.name) / "clip.mp4"))
        cmd = build_command(spec, "ffmpeg")
        self.assertIn("-ss", cmd)
        self.assertIn("00:00:08.380", cmd)
        self.assertIn("libx264", cmd)  # precise 默认重编码

    def test_clip_padding(self):
        spec = ClipSpec("/fake/movie.mp4", 8.38, 12.63, "out.mp4", padding=0.5)
        s, e = spec.resolved()
        self.assertAlmostEqual(s, 7.88)
        self.assertAlmostEqual(e, 13.13)

    def test_clip_dry_run_no_exec(self):
        # dry-run 不依赖 ffmpeg 是否存在，也不读取片源内容
        fake_video = Path(self.tmp.name) / "movie.mp4"
        fake_video.write_bytes(b"fake")
        spec = ClipSpec(str(fake_video), 1.0, 2.0, str(Path(self.tmp.name) / "c.mp4"))
        result = execute(spec, dry_run=True)
        self.assertIn(result["status"], {"dry-run", "no-ffmpeg"})
        self.assertIn("ffmpeg", result["command"])

    def test_clip_real_execution(self):
        # 本机 ffmpeg 可用时，用真实测试片跑一次精准剪辑
        from cinefinder.clipper import find_ffmpeg
        exe = find_ffmpeg()
        if not exe:
            self.skipTest("未找到 ffmpeg，跳过真实剪辑测试")
        root = Path(__file__).resolve().parents[1]
        source = root / "sample" / "test_movie.mp4"
        if not source.exists():
            self.skipTest("测试片源不存在，跳过")
        out = Path(self.tmp.name) / "real_clip.mp4"
        spec = ClipSpec(str(source), 8.38, 12.63, str(out), padding=0.3)
        result = execute(spec)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(out.exists() and out.stat().st_size > 0)
        self.assertAlmostEqual(result["duration"], 4.85, places=2)


class TestEmbeddedSubtitle(unittest.TestCase):
    def test_probe_existing_track(self):
        from cinefinder.clipper import find_ffmpeg
        from cinefinder.embedded import find_ffprobe
        if not find_ffmpeg() or not find_ffprobe():
            self.skipTest("未找到 ffmpeg/ffprobe，跳过")
        video = ROOT / "sample" / "embedded_sub.mkv"
        if not video.exists():
            self.skipTest("测试片不存在，跳过")
        tracks = probe_tracks(video)
        self.assertTrue(tracks)
        self.assertTrue(pick_track(tracks))
        self.assertEqual(pick_track(tracks)["language"], "chi")

    def test_extract_to_srt(self):
        from cinefinder.clipper import find_ffmpeg
        from cinefinder.embedded import find_ffprobe
        if not find_ffmpeg() or not find_ffprobe():
            self.skipTest("未找到 ffmpeg/ffprobe，跳过")
        video = ROOT / "sample" / "embedded_sub.mkv"
        if not video.exists():
            self.skipTest("测试片不存在，跳过")
        with tempfile.TemporaryDirectory() as td:
            path, info = extract(video, out_dir=td)
            cues = parse_file(path)
            self.assertEqual(len(cues), 7)
            self.assertTrue(any("Te quiero" in c.text for c in cues))

    def test_no_track_raises(self):
        from cinefinder.clipper import find_ffmpeg
        from cinefinder.embedded import find_ffprobe
        if not find_ffmpeg() or not find_ffprobe():
            self.skipTest("未找到 ffmpeg/ffprobe，跳过")
        video = ROOT / "sample" / "test_movie.mp4"
        if not video.exists():
            self.skipTest("测试片不存在，跳过")
        with self.assertRaises(SubtitleError) as ctx:
            probe_tracks(video)
            extract(video)
        self.assertIn("硬字幕", str(ctx.exception))


class TestSmartPipeline(unittest.TestCase):
    def test_catalog_demo(self):
        from cinefinder.smart.catalog import resolve
        entries, note = resolve("指环王系列")
        self.assertEqual(len(entries), 3)
        self.assertTrue(all(e.source == "demo" for e in entries))

    def test_subtitle_fetch_demo(self):
        from cinefinder.smart.catalog import resolve
        from cinefinder.smart.subtitles import fetch_all
        entries, _ = resolve("指环王系列")
        docs, notes = fetch_all(entries)
        self.assertEqual(len(docs), 3)
        self.assertTrue(all(d.cues for d in docs))

    def test_semantic_search(self):
        from cinefinder.smart.catalog import resolve
        from cinefinder.smart.subtitles import fetch_all
        from cinefinder.smart import indexer
        entries, _ = resolve("指环王系列")
        docs, _ = fetch_all(entries)
        n, mode = indexer.build_index(docs)
        self.assertGreater(n, 0)
        hits = indexer.search("我的宝贝", top_k=3)
        self.assertTrue(hits)
        self.assertIn("宝贝", hits[0].segment.text)
        self.assertGreater(hits[0].score, 0.5)

    def test_full_resolve(self):
        from cinefinder.smart.pipeline import resolve_query
        r = resolve_query("漫威系列电影", "我是钢铁侠", top_k=5)
        self.assertEqual(len(r.entries), 3)
        self.assertTrue(r.hits)
        self.assertTrue(any("钢铁侠" in h.segment.title for h in r.hits))

    def test_batch_clip_out_of_range(self):
        from cinefinder.smart.pipeline import batch_clip
        root = Path(__file__).resolve().parents[1]
        video = root / "sample" / "embedded_sub.mkv"
        if not video.exists():
            self.skipTest("测试片不存在，跳过")
        results = batch_clip([
            {"title": "超时", "video": str(video), "start": 312, "end": 315},
        ])
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[0]["status"], "out-of-range")


if __name__ == "__main__":
    unittest.main(verbosity=2)
