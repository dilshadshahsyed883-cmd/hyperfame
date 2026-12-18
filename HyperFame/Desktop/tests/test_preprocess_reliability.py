from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from hyperfame.core.media_library import scan_media_folder, referenced_media_paths
from hyperfame.core.narration_publish import publish_narration


class PreProcessReliabilityTests(unittest.TestCase):
    def test_image_dimensions_and_health(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new("RGB", (320, 200)).save(root / "good.png")
            (root / "bad.jpg").write_bytes(b"invalid")
            assets = {item.filename: item for item in scan_media_folder(root)}
            self.assertEqual((assets["good.png"].width, assets["good.png"].height), (320, 200))
            self.assertEqual(assets["good.png"].probe_status, "ok")
            self.assertEqual(assets["bad.jpg"].probe_status, "unreadable")
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                scan_media_folder(root, cancel_event=cancel)

    def test_exact_reference_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            paths=referenced_media_paths({"title":"b.mp4","assets":[{"relative_path":"sub/a.mp4"}]},root)
            self.assertEqual(paths,{root / "sub" / "a.mp4"})

    def test_publish_rolls_back_when_install_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staged = root / ".stage" / "project"
            path = Path("Narration/narration.mp3")
            for base, value in ((root, b"old"), (staged, b"new")):
                (base / path).parent.mkdir(parents=True, exist_ok=True)
                (base / path).write_bytes(value)
            from os import replace
            def fail_install(source, dest):
                if Path(source) == staged / path:
                    raise OSError("simulated failure")
                return replace(source, dest)
            with patch("hyperfame.core.narration_publish.os.replace", side_effect=fail_install):
                with self.assertRaises(OSError):
                    publish_narration(root, staged)
            self.assertEqual((root / path).read_bytes(), b"old")
            publish_narration(root, staged)
            self.assertEqual((root / path).read_bytes(), b"new")
