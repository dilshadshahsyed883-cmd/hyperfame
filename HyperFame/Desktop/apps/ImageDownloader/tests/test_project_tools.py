import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from project_tools import parse_queue, project_images, finish_image, prepare_downloaded_image, download_prepared_images


class ProjectToolsTests(unittest.TestCase):
    def test_queue_counts(self):
        self.assertEqual(parse_queue("alpha, 5\nbeta\n", 30), [("alpha", 5), ("beta", 30)])
        self.assertEqual(parse_queue("Lahore, Pakistan", 4), [("Lahore, Pakistan", 4)])
        for invalid in ("", "a,0", "a,1001", ",5"):
            with self.assertRaises(ValueError):
                parse_queue(invalid, 30)

    def test_finish_webp_and_portrait(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            landscape = root / "scene.webp"
            portrait = root / "portrait.jpg"
            Image.new("RGB", (800, 600)).save(landscape)
            Image.new("RGB", (500, 800)).save(portrait)
            self.assertEqual(set(project_images(root)), {landscape, portrait})
            converted = finish_image(landscape, root)
            self.assertEqual(converted.suffix, ".jpg")
            self.assertEqual(converted.parent, root / "Clips")
            with Image.open(converted) as image:
                self.assertEqual(image.size, (800, 450))
            with Image.open(finish_image(portrait, root)) as image:
                self.assertEqual(image.size, (500, 800))
            self.assertTrue(landscape.exists())
            self.assertTrue(portrait.exists())
            self.assertEqual(converted, finish_image(landscape, root))
            self.assertEqual(len(list((root / "Clips").glob("scene*.jpg"))), 1)
            self.assertEqual(set(project_images(root)), {landscape, portrait})

    def test_automatic_ratio_studio_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, size, expected in (("wide.webp", (800, 600), (800, 450)),
                                         ("portrait.webp", (500, 800), (500, 800)),
                                         ("square.png", (800, 800), (800, 450))):
                path = root / name
                Image.new("RGB", size, "blue").save(path)
                result = prepare_downloaded_image(path, root)
                with Image.open(result) as actual:
                    self.assertEqual(actual.size, expected)
                    if path.suffix == ".webp":
                        self.assertEqual(result.suffix, ".jpg")
                        self.assertEqual(actual.format, "JPEG")
                self.assertEqual(result.parent, root / "Clips")
                self.assertEqual(result, prepare_downloaded_image(path, root))
                self.assertTrue(path.exists())

    def test_download_pipeline_finishes_every_saved_image(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            quality = SimpleNamespace(sources=[])
            fake_crawler = SimpleNamespace(iter_bing_image_batches=lambda *a, **k: iter([["url"]]))
            cached = []
            def download(urls, destination, **kwargs):
                raw = Path(destination) / "download.webp"
                self.assertEqual(raw.parent.parent, root / "cache")
                Image.new("RGB", (800, 600)).save(raw)
                cached.append(raw)
                quality.sources.append({"file": raw.name})
                kwargs["saved_paths"].append(str(raw))
                return 1
            fake_downloader = SimpleNamespace(download_images=download)
            with patch.dict(sys.modules, {"crawler":fake_crawler,"downloader":fake_downloader}):
                result=download_prepared_images("example",1,root,quality=quality,log=lambda x:None)
            self.assertFalse(cached[0].exists())
            self.assertFalse(cached[0].parent.exists())
            self.assertEqual(project_images(root), [])
            self.assertEqual(result["downloaded"],1)
            self.assertEqual(result["failed"],[])
            self.assertEqual(quality.sources[0]["prepared_file"],"Clips/download.jpg")
            with Image.open(result["outputs"][0]) as actual:
                self.assertEqual(actual.format,"JPEG")
                self.assertEqual(actual.size,(800,450))

    def test_failed_finishing_retains_cached_source_and_user_files(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "user.jpg"
            Image.new("RGB", (800, 600)).save(original)
            quality = SimpleNamespace(sources=[])
            cache_paths = []
            def download(urls, destination, **kwargs):
                raw = Path(destination) / "failed.jpg"
                Image.new("RGB", (800, 600)).save(raw)
                cache_paths.append(raw)
                quality.sources.append({"file": raw.name})
                kwargs["saved_paths"].append(str(raw))
            crawler = SimpleNamespace(iter_bing_image_batches=lambda *a, **k: iter([["url"]]))
            downloader = SimpleNamespace(download_images=download)
            with patch.dict(sys.modules, {"crawler": crawler, "downloader": downloader}), \
                 patch("project_tools.prepare_downloaded_image", side_effect=OSError("disk full")):
                result = download_prepared_images("example", 1, root, quality=quality, log=lambda x: None)
            self.assertEqual(result["outputs"], [])
            self.assertEqual(len(result["failed"]), 1)
            self.assertTrue(cache_paths[0].is_file())
            self.assertTrue(original.is_file())

    def test_restore_hash_of_published_image(self):
        import json
        from types import SimpleNamespace
        from project_tools import _restore_prepared_hashes
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clips = root / "Clips"
            clips.mkdir()
            Image.new("RGB", (800, 450)).save(clips / "ready.jpg")
            digest = "ab" * 32
            (root / "image-sources-test.json").write_text(json.dumps([
                {"sha256": digest, "prepared_file": "Clips/ready.jpg"},
                {"sha256": "cd" * 32, "prepared_file": "Clips/missing.jpg"},
            ]))
            quality = SimpleNamespace(hashes=set())
            _restore_prepared_hashes(root, quality)
            self.assertEqual(quality.hashes, {bytes.fromhex(digest)})

    def test_convert_and_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "alpha.webp"
            Image.new("RGB", (800, 600)).save(image)
            copied = finish_image(image, root, "collect")
            self.assertEqual(copied.read_bytes(), image.read_bytes())
            converted = finish_image(image, root, "convert")
            with Image.open(converted) as result:
                self.assertEqual(result.size, (800, 600))
            self.assertIsNone(finish_image(converted, root, "convert"))

    def test_invalid_image_no_partial_export(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "bad.jpg"
            source.write_bytes(b"not an image")
            with self.assertRaises(Exception):
                finish_image(source, root)
            self.assertEqual(list((root / "Clips").iterdir()), [])
            self.assertTrue(source.exists())


if __name__ == "__main__":
    unittest.main()

