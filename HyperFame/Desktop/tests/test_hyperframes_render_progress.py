import unittest

from hyperfame.integrations.hyperframes.progress import RenderProgress


class HyperFramesRenderProgressTests(unittest.TestCase):
    def test_machine_progress_chunking_and_live_metrics(self):
        monitor = RenderProgress(20, 30, now=0)
        self.assertEqual(monitor.metrics(now=2)["elapsed_seconds"], 2)
        self.assertIsNone(monitor.metrics(now=2)["fps"])
        monitor.feed('@hf-progress {"code":"capture","done":0,', now=2)
        monitor.feed('"total":600,"pct":20}\n', now=2)
        monitor.feed('@hf-progress {"code":"capture","done":120,"total":600,"pct":40}\n', now=6)
        result = monitor.metrics(now=6)
        self.assertEqual(result["progress"], 40)
        self.assertEqual(result["fps"], 30)
        self.assertEqual(result["speed"], "1.00x")
        self.assertEqual(result["frame"], 120)
        self.assertEqual(result["elapsed_seconds"], 6)
        self.assertEqual(result["remaining_seconds"], 9)
        # This is a human progress line, not a second independent frame counter.
        monitor.feed("████░░  32%  Capturing frame 80/600\n", now=7)
        self.assertEqual(monitor.metrics(now=7)["progress"], 40)

    def test_stage_change_and_final_metrics(self):
        monitor = RenderProgress(20, 30, now=10)
        monitor.feed('@hf-progress {"code":"capture","done":600,"total":600,"pct":75}\n', now=20)
        monitor.feed('@hf-progress {"code":"encode","done":0,"total":600,"pct":75}\n', now=21)
        self.assertIsNone(monitor.metrics(now=21)["fps"])
        monitor.feed('@hf-progress {"code":"encode","done":300,"total":600,"pct":85}\n', now=26)
        self.assertEqual(monitor.metrics(now=26)["fps"], 60)
        monitor.feed('@hf-progress {"code":"assemble","pct":100}\n', now=29)
        self.assertEqual(monitor.metrics(now=29)["progress"], 99)
        done = monitor.metrics(now=30, completed=True, terminal=True)
        self.assertEqual(done["progress"], 100)
        self.assertEqual(done["elapsed_seconds"], 20)
        self.assertEqual(done["remaining_seconds"], 0)
        self.assertEqual(done["fps"], 30)
        self.assertEqual(done["speed"], "1.00x")
        self.assertEqual(done["frame"], 600)

    def test_failure_and_partial_stderr_do_not_claim_completion(self):
        monitor = RenderProgress(10, 30, now=0)
        monitor.feed('@hf-progress {"code":"capture","done":0,', now=1)
        monitor.feed('CLI failed\n', "stderr", now=1)
        monitor.feed('"total":300,"pct":5}\n', now=1)
        monitor.feed('@hf-progress {"code":"capture","done":30,"total":300,"pct":15}', now=2)
        monitor.flush(now=2)
        result = monitor.metrics(now=3, terminal=True)
        self.assertEqual(result["progress"], 15)
        self.assertEqual(result["frame"], 30)
        self.assertIsNone(result["remaining_seconds"])

    def test_fallback_and_invalid_lines(self):
        monitor = RenderProgress(10, 30, now=0)
        monitor.feed("Warning: 99% of something unrelated\n", now=1)
        monitor.feed('@hf-progress {"code":[],"pct":99}\n', now=1)
        self.assertEqual(monitor.metrics(now=1)["progress"], 0)
        monitor.feed("\x1b[31m████░░\x1b[0m  40%  Capturing frame 90/300\r", now=2)
        monitor.feed("██████░░  50%  Capturing frame 150/300\n", now=4)
        result = monitor.metrics(now=4)
        self.assertEqual(result["progress"], 50)
        self.assertEqual(result["fps"], 30)


if __name__ == "__main__":
    unittest.main()
