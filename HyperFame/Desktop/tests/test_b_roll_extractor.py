from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from hyperfame.modules.b_roll_extractor import (FolderQueue, SegmentCursor,
    build_ffmpeg_args, keep_file, next_numbered_output, sanitize_keyword)

class FolderQueueTests(unittest.TestCase):
    def test_stable_natural_order_and_temp_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"clip 10.mp4").write_bytes(b"10")
            (root/"clip 2.mp4").write_bytes(b"2")
            (root/"clip 3.converting.mp4").write_bytes(b"tmp")
            q=FolderQueue(root)
            self.assertEqual(q.scan(now=1), [])
            self.assertEqual([p.name for p in q.scan(now=4)], ["clip 2.mp4","clip 10.mp4"])
    def test_changed_file_restarts_stability_timer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); p=root/"clip.mp4"; p.write_bytes(b"one")
            q=FolderQueue(root); q.scan(now=1); p.write_bytes(b"two")
            self.assertEqual(q.scan(now=5), [])
            self.assertEqual(q.scan(now=8), [p])
    def test_keep_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/"clip.mp4"; source.write_bytes(b"new")
            kept=root/"Kept"; kept.mkdir(); (kept/"clip.mp4").write_bytes(b"old")
            target=keep_file(source)
            self.assertTrue(target.is_file()); self.assertFalse(source.exists())
            self.assertEqual((kept/"clip.mp4").read_bytes(), b"old")

class SegmentTests(unittest.TestCase):
    def test_safe_name_and_numbering_across_extensions(self):
        self.assertEqual(sanitize_keyword("B:Roll?"), "B_Roll_")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"B-roll 1.mp4").touch(); (root/"B-roll 2.mkv").touch()
            self.assertEqual(next_numbered_output(root,"B-roll",".mp4").name,"B-roll 3.mp4")
    def test_ffmpeg_stream_copy_is_no_overwrite(self):
        args=build_ffmpeg_args("in.mp4","out.mp4",2500,3000)
        self.assertIn("copy",args); self.assertIn("-n",args); self.assertNotIn("-y",args)
        self.assertIn("2.500",args); self.assertIn("3.000",args)
    def test_segment_cursor_skip_seek_and_end(self):
        c=SegmentCursor(10000,3000)
        self.assertEqual(c.replay(),(0,3000)); self.assertEqual(c.skip(2),6000)
        self.assertEqual(c.seek(9500),9500); self.assertEqual(c.end_ms,10000)
        self.assertEqual(c.skip(),10000); self.assertTrue(c.finished)

if __name__ == "__main__": unittest.main()
