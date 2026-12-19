"""Regression coverage for the integrated Clip Reviewer."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QTabWidget
    from PySide6.QtMultimedia import QVideoFrame
    from PySide6.QtMultimediaWidgets import QVideoWidget
    from PySide6.QtTest import QTest
    from hyperfame.ui.preprocess_jobs import PreProcessJobsPanel
    from hyperfame.ui.clip_reviewer_workspace import ClipReviewerWorkspace
except ModuleNotFoundError as exc:
    if not exc.name.startswith("PySide6"):
        raise
    QApplication = None

if QApplication:
    class ProjectContext(QObject):
        projectChanged = Signal()
        projectUpdated = Signal()

        def __init__(self, root):
            super().__init__()
            self.root = root


@unittest.skipUnless(QApplication, "PySide6 not installed")
class ClipReviewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_project_output_and_segment_navigation(self):
        with tempfile.TemporaryDirectory() as folder:
            context = ProjectContext(folder)
            reviewer = ClipReviewerWorkspace(context)
            try:
                self.assertTrue(reviewer.segment_output_edit.isReadOnly())
                self.assertEqual(reviewer.segment_output_edit.text(), str(Path(folder).resolve()))
                reviewer.segment_source = Path(folder) / "video.mp4"
                reviewer.segment_total_ms = 10000
                reviewer.segment_ready = True
                reviewer.segment_duration.setValue(3)
                reviewer.start_segment(0, autoplay=False)
                reviewer.skip_segment(2)
                self.assertEqual((reviewer.segment_start_ms, reviewer.segment_end_ms), (6000, 9000))
                reviewer.skip_segment(5)
                self.assertEqual(reviewer.segment_start_ms, 10000)
                self.assertFalse(reviewer.segment_keep.isEnabled())
                context.root = None
                context.projectChanged.emit()
                reviewer.start_segment(0, autoplay=False)
                self.assertFalse(reviewer.segment_keep.isEnabled())
            finally:
                reviewer.close()

    def test_native_segment_video_output_and_delayed_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            reviewer = ClipReviewerWorkspace(ProjectContext(folder))
            try:
                self.assertIsInstance(reviewer.segment_video, QVideoWidget)
                self.assertEqual(reviewer.segment_player.videoOutput(), reviewer.segment_video)
                reviewer.segment_source = Path(folder) / "video.mp4"
                reviewer.segment_total_ms = 10000
                reviewer.segment_ready = True
                reviewer.start_segment(0, autoplay=False)
                reviewer.segment_window_playing = True
                reviewer._segment_frame(QVideoFrame())  # Invalid frames must not unlock KEEP.
                reviewer.segment_position_changed(reviewer.segment_end_ms)
                self.assertTrue(reviewer.segment_window_playing)
                self.assertFalse(reviewer.segment_keep.isEnabled())
                reviewer._segment_frame()
                self.assertTrue(reviewer.segment_keep.isEnabled())
                reviewer.segment_position_changed(reviewer.segment_end_ms)
                self.assertFalse(reviewer.segment_window_playing)
            finally:
                reviewer.close()

    def test_segment_preview_requires_decoded_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            reviewer = ClipReviewerWorkspace(ProjectContext(folder))
            try:
                self.assertFalse(hasattr(reviewer, "ffmpeg_browse"))
                reviewer.segment_source = Path(folder) / "video.mp4"
                reviewer.segment_total_ms = 10000
                reviewer.segment_ready = True
                reviewer.start_segment(0, autoplay=False)
                self.assertFalse(reviewer.segment_keep.isEnabled())
                reviewer._segment_frame()
                self.assertTrue(reviewer.segment_keep.isEnabled())
                reviewer.start_segment(3000, autoplay=False)
                self.assertFalse(reviewer.segment_keep.isEnabled())
            finally:
                reviewer.close()

    def test_keep_advances_while_serial_exports_run_without_layout_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reviewer = ClipReviewerWorkspace(ProjectContext(root))
            pages = QTabWidget()
            pages.addTab(reviewer, "Local Video")
            monitor = PreProcessJobsPanel(pages, ["B-Roll Extractor"])
            release = threading.Event()
            entered = threading.Event()
            ranges = []

            def fake_extract(source, output, keyword, start, duration, ffmpeg, cancel_event):
                ranges.append((start, duration, keyword))
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test timed out")
                return root / f"saved-{start}.mp4"

            try:
                with patch("hyperfame.ui.clip_reviewer_workspace.extract_segment", fake_extract), \
                     patch.object(reviewer, "_ffmpeg", return_value="ffmpeg"):
                    reviewer.segment_source = root / "video.mp4"
                    reviewer.segment_total_ms = 10000
                    reviewer.segment_ready = True
                    reviewer.segment_duration.setValue(3)
                    reviewer.keyword_edit.setText("First")
                    reviewer.start_segment(0, autoplay=False)
                    reviewer._segment_frame()
                    reviewer.keep_segment()
                    self.assertTrue(entered.wait(2))
                    self.assertEqual(reviewer.segment_start_ms, 3000)
                    monitor.refresh()
                    self.assertTrue(monitor.lines[0][0].isHidden())
                    self.assertTrue(monitor.cancel_all.isEnabled())
                    self.assertTrue(monitor.has_active_jobs())
                    reviewer.keyword_edit.setText("Second")
                    reviewer._segment_frame()
                    self.assertTrue(reviewer.segment_keep.isEnabled())
                    reviewer.keep_segment()
                    self.assertEqual(reviewer.segment_start_ms, 6000)
                    self.assertEqual(len(reviewer.segment_export_queue), 1)
                    release.set()
                    deadline = time.monotonic() + 5
                    while reviewer.segment_worker and time.monotonic() < deadline:
                        QTest.qWait(10)
                    self.assertIsNone(reviewer.segment_worker)
                    self.assertEqual(ranges, [(0, 3000, "First"), (3000, 3000, "Second")])
                    self.assertEqual(reviewer.segment_start_ms, 6000)
                    self.assertEqual(reviewer.segment_exports_saved, 2)
                    monitor.refresh()
                    self.assertTrue(monitor.lines[0][0].isHidden())
                    self.assertFalse(monitor.has_active_jobs())
            finally:
                release.set()
                deadline = time.monotonic() + 5
                while reviewer.segment_worker and time.monotonic() < deadline:
                    QTest.qWait(10)
                monitor.close()
                reviewer.close()

    def test_folder_keep_and_recycle_use_native_backend(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("clip 1.mp4", "clip 2.mp4"):
                (root / name).write_bytes(b"fake video")
            reviewer = ClipReviewerWorkspace(ProjectContext(root))
            reviewer.show()
            try:
                reviewer.open_folder(folder)
                reviewer.queue.observed = {
                    p: (sig, stamp - 3) for p, (sig, stamp) in reviewer.queue.observed.items()
                }
                reviewer.scan()
                self.assertEqual(reviewer.current.name, "clip 1.mp4")
                reviewer.decide("keep")
                reviewer.decide("delete")
                self.assertEqual(reviewer.operation, "keep")
                reviewer.finish_decision()
                self.assertTrue((root / "Kept" / "clip 1.mp4").exists())
                self.assertEqual(reviewer.current.name, "clip 2.mp4")
                reviewer.decide("delete")
                with patch("hyperfame.ui.clip_reviewer_workspace.recycle_file",
                           side_effect=lambda path: path.unlink()) as recycle:
                    reviewer.finish_decision()
                    recycle.assert_called_once_with(root / "clip 2.mp4")
                self.assertIsNone(reviewer.current)
            finally:
                reviewer.close()


if __name__ == "__main__":
    unittest.main()

