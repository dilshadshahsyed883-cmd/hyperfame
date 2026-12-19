from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hyperfame.core.project import create_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.headless_production.studio_captions import caption_sources, generate_captions
from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest


class StudioCaptionsTests(unittest.TestCase):
    def test_target_trim_speed_regeneration_and_render_contract(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = create_project(root, "Captions")
            for ident, filename, kind in [("voice", "voice.mp3", "audio"),
                                           ("support", "S2C3.mp4", "video"),
                                           ("broll", "Broll.mp4", "video"),
                                           ("music", "score.mp3", "audio")]:
                (root / filename).touch()
                project["assets"].append(dict(asset_id=ident, path=filename, media_type=kind))
            project["timeline"] = TimelineDocument(tracks=[
                TimelineTrack("Narration", kind="audio", track_id="n"),
                TimelineTrack("Visual", track_id="v", order=1),
                TimelineTrack("Music", kind="audio", track_id="m", order=2)],
                clips=[TimelineClip("voice", "n", 4, 2, kind="audio", source_in=3, playback_rate=2, clip_id="n1"),
                       TimelineClip("support", "v", 6, 2, clip_id="s1"),
                       TimelineClip("broll", "v", 8, 1, clip_id="b1"),
                       TimelineClip("music", "m", 0, 9, kind="audio", clip_id="m1")]).to_dict()
            options = dict(narration=True, supporting=True, words=3, size=50)
            self.assertEqual([c.clip_id for c, _, _ in caption_sources(project, options)], ["n1", "s1"])
            words = [dict(word=w, start=i*.2, end=(i+1)*.2) for i, w in enumerate("one two three four five six".split())]
            with patch("hyperfame.modules.headless_production.studio_captions._extract_audio_chunk") as extract, \
                 patch("hyperfame.modules.headless_production.studio_captions.transcribe_audio_file", return_value={"words": words}):
                result, count = generate_captions(root, project, options, "test")
                self.assertEqual(extract.call_args_list[0].args[2:], (3, 4))
                self.assertEqual(count, 4)
                captions = [c for c in result["timeline"]["clips"] if c["kind"] == "text"]
                self.assertAlmostEqual(captions[0]["duration"], .3)
                self.assertEqual(captions[0]["start"], 4)
                self.assertEqual(captions[0]["properties"]["text"], "one two three")
                self.assertEqual(captions[2]["start"], 6)
                again, count = generate_captions(root, result, dict(options, supporting=False), "test")
                self.assertEqual(count, 2)
                self.assertEqual(sum(c["kind"] == "text" for c in again["timeline"]["clips"]), 4)
            # The separately provisioned font catalogue is not needed to test the mapping.
            with patch("hyperfame.integrations.gpu_worker.adapter.resolve_gpu_font_family", return_value="Hanken Grotesk"):
                manifest = build_concat_manifest(root, result)
            native = [c for c in manifest["clips"] if c["kind"] == "text"]
            self.assertEqual(len(native), 4)
            self.assertAlmostEqual(native[0]["text"]["fontSize"], 50/1080)
            self.assertEqual(native[0]["offsetY"], .35)


if __name__ == "__main__":
    unittest.main()
