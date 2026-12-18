from __future__ import annotations
import json, tempfile, unittest
from pathlib import Path
from hyperfame.modules.supporting_clips_extractor.engine import (
    build_manual_scan, clip_filename, load_batch_json, load_scan_result,
    parse_timestamp, safe_project_name, youtube_video_url,
)

class SupportingClipsBackendTests(unittest.TestCase):
    def test_timestamp_parsing(self):
        self.assertEqual(parse_timestamp("01:02:03.125"), 3723125)
        self.assertEqual(parse_timestamp("12.5"), 12500)
    def test_timestamp_rejects_invalid_seconds(self):
        with self.assertRaises(ValueError): parse_timestamp("00:61:00")
    def test_manual_scan_contract(self):
        scan = build_manual_scan(10000, "a"*64, [(0, 2500), (3000, 9000)])
        self.assertEqual(scan["state"], "review")
        self.assertEqual(len(scan["ranges"]), 2)
    def test_manual_scan_rejects_out_of_bounds(self):
        with self.assertRaises(ValueError): build_manual_scan(10000, "a"*64, [(0, 11000)])
    def test_load_gpu_scan(self):
        data = {"state":"review","duration_ms":10000,"source_sha256":"b"*64,
                "ranges":[{"start_ms":0,"end_ms":1000}]}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"scan.json"
            path.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(load_scan_result(path)["ranges"][0]["end_ms"],1000)
    def test_youtube_url(self):
        self.assertEqual(youtube_video_url("https://youtu.be/abcdefghijk"),
                         "https://www.youtube.com/watch?v=abcdefghijk")
        with self.assertRaises(ValueError): youtube_video_url("https://www.youtube.com/playlist?list=abc")
    def test_batch_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"batch.json"
            path.write_text(json.dumps({"version":1,"videos":[{"url":"https://youtu.be/abcdefghijk",
                "segments":[{"start":"10","end":"12.5"}]}]}),encoding="utf-8")
            self.assertEqual(load_batch_json(path)[0]["scan"]["ranges"][0]["end_ms"],12500)
    def test_safe_names(self):
        self.assertEqual(safe_project_name("../A:B"),"A_B")
        self.assertEqual(clip_filename(2,3),"S2C3.mp4")

if __name__ == "__main__": unittest.main()
