from pathlib import Path
import hashlib
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hyperfame.core.project import create_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.headless_production.studio_captions import caption_sources, generate_captions
from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest


class StudioCaptionsTests(unittest.TestCase):
    def _section_project(self, root):
        project = create_project(root, "Sections")
        (root / "Narration/Sections").mkdir(parents=True, exist_ok=True)
        (root / "Analysis/Sections").mkdir(parents=True, exist_ok=True)
        sections = []
        for number, offset in [(1, 0), (2, 4)]:
            sid = f"section_{number:03d}"
            relative = f"Narration/Sections/{sid}.mp3"
            audio = root / relative
            audio.write_bytes(f"section {number}".encode())
            digest = hashlib.sha256(audio.read_bytes()).hexdigest()
            target = f"Analysis/Sections/{sid}.json"
            section = dict(section_id=sid, audio_file=relative, audio_sha256=digest,
                           duration_ms=3000, timeline_start=offset, timeline_end=offset + 3,
                           transcript_file=target)
            sections.append(section)
            words = [dict(word=w, start=i*.2, end=(i+1)*.2)
                     for i, w in enumerate(("one two three" if number == 1 else "four five six").split())]
            (root / target).write_text(json.dumps(dict(section_id=sid, audio_file=relative,
                audio_sha256=digest, timestamp_origin="section_audio_start", time_unit="seconds",
                text=" ".join(w["word"] for w in words), segments=[dict(text="speech", start=0, end=.6)],
                words=words)), encoding="utf-8")
        assembled = "Narration/narration.mp3"
        (root / assembled).write_bytes(b"combined")
        (root / "Narration/narration_sections.json").write_text(json.dumps(
            dict(status="completed", assembled_audio=assembled, sections=sections)), encoding="utf-8")
        project["assets"].append(dict(asset_id="voice", path=assembled, media_type="audio"))
        project["timeline"] = TimelineDocument(tracks=[TimelineTrack("Narration", kind="audio", track_id="n")],
            clips=[TimelineClip("voice", "n", 10, 3.5, kind="audio", source_in=0, playback_rate=2,
                                    clip_id="n1")]).to_dict()
        return project

    def test_combined_narration_reuses_sections_without_key_or_audio_extraction(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self._section_project(root)
            options = dict(narration=True, words=3, size=50)
            with patch("hyperfame.modules.headless_production.studio_captions._extract_audio_chunk") as extract, \
                 patch("hyperfame.modules.headless_production.studio_captions.transcribe_audio_file") as transcribe:
                result, count = generate_captions(root, project, options, "")
                extract.assert_not_called()
                transcribe.assert_not_called()
            self.assertEqual(count, 2)
            captions = [c for c in result["timeline"]["clips"] if c["kind"] == "text"]
            self.assertEqual([c["properties"]["text"] for c in captions], ["one two three", "four five six"])
            self.assertEqual([c["start"] for c in captions], [10, 12])

    def test_only_invalid_section_is_uploaded(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self._section_project(root)
            (root / "Analysis/Sections/section_002.json").write_text("{}", encoding="utf-8")
            words = [dict(word=w, start=i*.2, end=(i+1)*.2) for i, w in enumerate("new timed words".split())]
            with patch("hyperfame.modules.headless_production.studio_captions._extract_audio_chunk") as extract, \
                 patch("hyperfame.modules.headless_production.studio_captions.transcribe_audio_file", return_value={"words": words}) as transcribe:
                result, count = generate_captions(root, project, dict(narration=True, words=3), "test")
                extract.assert_called_once()
                self.assertEqual(extract.call_args.args[2:], (4, 3))
                transcribe.assert_called_once()
            self.assertEqual(count, 2)
            self.assertEqual([c["properties"]["text"] for c in result["timeline"]["clips"] if c["kind"] == "text"],
                             ["one two three", "new timed words"])

    def test_direct_section_transcript_trim_is_mapped_to_timeline(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self._section_project(root)
            project["assets"][-1]["path"] = "Narration/Sections/section_002.mp3"
            project["timeline"] = TimelineDocument(tracks=[TimelineTrack("Narration", kind="audio", track_id="n")],
                clips=[TimelineClip("voice", "n", 5, 1, kind="audio", source_in=.2, clip_id="n1")]).to_dict()
            with patch("hyperfame.modules.headless_production.studio_captions._extract_audio_chunk") as extract, \
                 patch("hyperfame.modules.headless_production.studio_captions.transcribe_audio_file") as transcribe:
                result, count = generate_captions(root, project, dict(narration=True, words=3), "")
                extract.assert_not_called()
                transcribe.assert_not_called()
            self.assertEqual(count, 1)
            caption = next(c for c in result["timeline"]["clips"] if c["kind"] == "text")
            self.assertEqual(caption["properties"]["text"], "five six")
            self.assertEqual(caption["start"], 5)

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
