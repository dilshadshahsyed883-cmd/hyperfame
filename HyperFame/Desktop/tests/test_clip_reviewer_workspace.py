"""Regression coverage for the integrated Clip Reviewer."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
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
