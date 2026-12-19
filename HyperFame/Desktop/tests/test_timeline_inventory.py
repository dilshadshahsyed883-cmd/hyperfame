import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hyperfame.core.media_library import MediaAsset
from hyperfame.core.timeline_inventory import build_timeline_inventory, register_timeline_inventory


class TimelineInventoryTests(unittest.TestCase):
    def test_scoped_categories_real_ids_and_verified_narration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = {"Clips/player.jpg": "image", "media/highlight.mp4": "video",
                     "media/S2C3.mp4": "video", "Narration/Sections/section_001.mp3": "audio",
                     "Narration/narration.mp3": "audio", "Music/theme.mp3": "audio",
                     "media/proxies/cache.mp4": "video", "exports/final.mp4": "video",
                     "media/hyperframes/unregistered.webm": "video",
                     "media/hyperframes/overlay.webm": "video"}
            for relative in paths:
                p = root / relative
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(relative.encode())
            narration = "Narration/Sections/section_001.mp3"
            digest = hashlib.sha256((root / narration).read_bytes()).hexdigest()
            (root / "Narration/narration_sections.json").write_text(json.dumps({"sections": [{
                "section_id": "section_001", "audio_file": narration, "audio_sha256": digest,
                "status": "completed", "timeline_start": 0, "timeline_end": 3,
                "clip_after": "S2C3", "gap_after_ms": 1000, "text": "Opening"}]}))
            transcript = root / "Analysis/Sections/section_001.json"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(json.dumps({"section_id": "section_001", "audio_file": narration,
                "audio_sha256": digest, "time_unit": "seconds", "timestamp_origin": "section_audio_start",
                "segments": [{"start": 0, "end": 2, "text": "Opening"}]}))
            document = {"project_id": "p", "title": "Test", "settings": {"fps": 30},
                        "assets": [{"asset_id": "existing", "path": str(root / "missing/player.jpg"),
                                    "relative_path": "Clips/player.jpg", "custom": "keep"},
                                   {"asset_id": "overlay", "path": str(root / "media/hyperframes/overlay.webm")}],
                        "timeline": {"tracks": [{"track_id": "v", "name": "Visuals"}],
                                     "clips": [{"asset_id": "existing", "track_id": "v"}]}}
            def scan(root, *, include, **kwargs):
                return [MediaAsset("scan-id", str(root / rel), rel, Path(rel).name, kind,
                                  Path(rel).suffix, (root / rel).stat().st_size,
                                  duration=3 if kind != "image" else None,
                                  width=1920 if kind != "audio" else None,
                                  height=1080 if kind != "audio" else None,
                                  frame_rate=30 if kind == "video" else None,
                                  has_audio=kind == "audio", probe_status="ok")
                        for rel, kind in paths.items() if include(root / rel, kind)]
            with patch("hyperfame.core.timeline_inventory.scan_media_folder", scan):
                report, registrations = build_timeline_inventory(root, document)
                cats = report["categories"]
                self.assertEqual(len(registrations), 6)
                self.assertEqual(cats["images"][0]["asset_id"], "existing")
                self.assertEqual(cats["images"][0]["track_names"], ["Visuals"])
                self.assertEqual(cats["images"][0]["usage_count"], 1)
                self.assertEqual(cats["supporting_clips"][0]["clip_id"], "S2C3")
                self.assertEqual(cats["narration_segments"][0]["transcript"]["segments"][0]["text"], "Opening")
                self.assertEqual(cats["narration_segments"][0]["clip_after"], "S2C3")
                self.assertEqual(cats["overlays"][0]["asset_id"], "overlay")
                self.assertNotIn(str(root), json.dumps(report))
                self.assertNotIn("sha256", json.dumps(report))
                updated = register_timeline_inventory(root, document, registrations)
                self.assertEqual(updated["timeline"], document["timeline"])
                self.assertEqual(updated["assets"][0]["custom"], "keep")
                self.assertEqual(updated["assets"][0]["path"], str(root / "Clips/player.jpg"))
                ids = {asset["asset_id"] for asset in updated["assets"]}
                self.assertTrue(all(row["asset_id"] in ids for rows in cats.values() for row in rows))
                self.assertEqual(report, build_timeline_inventory(root, updated)[0])
                (root / narration).write_bytes(b"changed")
                refreshed, _ = build_timeline_inventory(root, updated)
                self.assertNotIn("transcript", refreshed["categories"]["narration_segments"][0])
                self.assertNotIn("timeline_start", refreshed["categories"]["narration_segments"][0])
                with self.assertRaisesRegex(ValueError, "Scan again"):
                    register_timeline_inventory(root, document, registrations)

    def test_real_image_scan_excludes_non_media_folders(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for rel in ("Clips/photo.jpg", "exports/render.jpg"):
                path = root / rel
                path.parent.mkdir()
                Image.new("RGB", (320, 180)).save(path)
            report, registrations = build_timeline_inventory(root, {"project_id": "p", "assets": []})
            self.assertEqual(len(registrations), 1)
            self.assertEqual(report["categories"]["images"][0]["aspect_ratio"], "16:9")


if __name__ == "__main__":
    unittest.main()
