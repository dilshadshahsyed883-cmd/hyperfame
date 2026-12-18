import json
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hyperfame.modules.b_roll_extractor.batch import (
    BatchRunner, build_batch, local_job, parse_sources, prepare_batch,
)
from hyperfame.modules.ai_video_studio.engines.nfl_clip_extractor.batch_json import load_batch

URL = "https://www.youtube.com/watch?v=abcdefghijk"
URL2 = "https://www.youtube.com/watch?v=ABCDEFGHIJK"


class BatchTests(unittest.TestCase):
    def test_inline_and_separate_keywords(self):
        self.assertEqual(parse_sources(URL + " | Football"), [(URL, "Football")])
        self.assertEqual(parse_sources(URL, "Football"), [(URL, "Football")])
        with self.assertRaises(ValueError):
            parse_sources(URL+"\n"+URL, "a\nb")

    def test_mixed_and_positional_keywords(self):
        mixed = URL + " | Stadium footage\n" + URL2
        expected = [(URL, "Stadium footage"), (URL2, "Training session")]
        self.assertEqual(parse_sources(mixed, "Training session"), expected)
        self.assertEqual(parse_sources(mixed, "\nTraining session"), expected)
        self.assertEqual(parse_sources(mixed, "Stadium footage\nTraining session"), expected)
        self.assertEqual(parse_sources("https://youtu.be/abcdefghijk\n\n" + URL2,
                                       "Stadium footage\n\nTraining session"), expected)
        with self.assertRaisesRegex(ValueError, "Conflicting keywords on URL line 1"):
            parse_sources(mixed, "Wrong\nTraining session")
        with self.assertRaisesRegex(ValueError, "Missing keyword on URL line 2"):
            parse_sources(mixed)
        with self.assertRaisesRegex(ValueError, "URL line 3"):
            parse_sources(URL + " | Stadium\n\nnot-a-url | Training")
        with self.assertRaisesRegex(ValueError, "Duplicate source on URL line 2"):
            parse_sources(URL + " | Stadium\nhttps://youtu.be/abcdefghijk | Training")

    def test_batch_distribution_and_validation(self):
        batch = build_batch([(URL, "Game", 30), (URL2, "Game", 20)], 10, 2, 4, random.Random(2))
        segments = [s for v in batch["videos"] for s in v["segments"]]
        self.assertEqual(len(segments), 10)
        self.assertEqual([s["name"] for s in segments], [f"Game {i}" for i in range(1, 11)])
        self.assertTrue(all(2 <= s["end"]-s["start"] <= 4 for s in segments))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"batch.json"
            p.write_text(json.dumps(batch))
            self.assertEqual(len(load_batch(p)), 2)
        with self.assertRaises(ValueError):
            build_batch([(URL, "Game", 2)], 2, 2, 6)

    def test_failed_source_does_not_stop_preparation(self):
        runner = BatchRunner()
        with patch("hyperfame.modules.b_roll_extractor.batch.engine.youtube_metadata",
                   side_effect=[RuntimeError("Unavailable"), ({"duration": 42}, [])]):
            usable, failures = prepare_batch(runner.job, [(URL, "A"), (URL2, "B")], 4, 2, 6)
        self.assertEqual(usable, [(URL2, "B", 42)])
        self.assertEqual(len(failures), 1)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_local_real_ffmpeg_project_output_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=blue:s=128x128:r=25:d=5", "-c:v", "libx264",
                            "-g", "25", str(source)], check=True)
            runner = BatchRunner()
            with self.assertRaises(ValueError):
                local_job(runner.job, source, "Game", 4000, 2000)
            job = local_job(runner.job, source, "Game", 1000, 2000)
            (root/"Game 1.mp4").write_bytes(b"existing")
            report, path = runner.run([job], root, cut_mode="accurate", encoder="cpu", cache=False)
            self.assertEqual(report["status"], "completed", report)
            self.assertEqual(report["completed"], 1)
            self.assertTrue((root/"Game 2.mp4").is_file())
            self.assertEqual((root/"Game 1.mp4").read_bytes(), b"existing")
            self.assertTrue(path.is_file())
            self.assertFalse(list(root.glob(".broll-*")))

    def test_cancellation_and_failed_source_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = BatchRunner()
            report, path = runner.run([], tmp, failures=[{"error": "Unavailable"}])
            self.assertEqual(report["status"], "failed")
            self.assertTrue(path.is_file())
            runner.cancel()
            job = {"source": URL, "scan": {"ranges": [{"start_ms": 0, "end_ms": 2000}]}}
            report, _ = runner.run([job], tmp)
            self.assertEqual(report["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
