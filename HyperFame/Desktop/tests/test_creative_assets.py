from __future__ import annotations

import copy
import struct
import sys
import tempfile
import unittest
import wave
from unittest import mock
from pathlib import Path

from PySide6.QtCore import QCoreApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hyperfame.core.project_context import ProjectContext
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.creative_assets import captions
from hyperfame.modules.creative_assets.catalog import (
    AssetSourceUnavailable,
    build_asset_manifest,
    build_catalogue,
    resolve_gpu_font_family,
)
from hyperfame.modules.creative_assets.service import (
    _synthesize_wav,
    add_mine_sound_to_timeline,
    import_user_sound_to_mine,
    list_mine_sounds,
    remove_mine_sound,
    apply_color_grading_recipe,
    clear_color_grading,
)
from hyperfame.modules.creative_assets.transition_sfx import (
    CUE_PREFIX,
    MEDIA_PREFIX,
    TRACK_ID,
    attach_render_projection,
)


class _Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class _FakeProjectContext:
    def __init__(self, root: Path, document: dict):
        self.root = root
        self.document = document
        self.is_open = True

    def replace_document(self, document, *, persist=True):
        self.document = copy.deepcopy(document)


class CreativeAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_source_catalogue_inventory_and_font_fallbacks(self):
        try:
            catalogue = build_catalogue()
        except AssetSourceUnavailable as exc:
            self.skipTest(str(exc))
        self.assertEqual(len(catalogue["sounds"]), 56)
        self.assertEqual(sum(item["kind"] == "bundled" for item in catalogue["sounds"]), 50)
        self.assertEqual(sum(item["kind"] == "synthesized" for item in catalogue["sounds"]), 6)
        self.assertEqual(len(catalogue["fonts"]), 37)
        self.assertEqual(sum(len(item["files"]) for item in catalogue["fonts"]), 52)
        self.assertEqual(len({item["license_path"] for item in catalogue["fonts"]}), 37)
        self.assertEqual(len(catalogue["font_fallback_families"]), 8)
        self.assertEqual(len(catalogue["text_presets"]), 32)
        self.assertEqual(len(catalogue["caption_presets"]), 9)
        self.assertEqual(len(catalogue["color_looks"]), 21)
        self.assertEqual(len(catalogue["cinematic_luts"]), 10)
        self.assertEqual(len(catalogue["overlays"]), 56)
        manifest = build_asset_manifest()
        self.assertTrue(manifest["records"])
        self.assertTrue(all(len(item["sha256"]) == 64 for item in manifest["records"]))
        self.assertEqual(
            [item["name"] for item in catalogue["color_grading_presets"]],
            ["Cinematic", "Sports Vibrant", "Dark Documentary", "Natural HD"],
        )

    def test_font_resolution_is_explicit(self):
        try:
            self.assertEqual(resolve_gpu_font_family("Cabinet Grotesk"), "Hanken Grotesk")
            self.assertEqual(resolve_gpu_font_family("Hanken Grotesk"), "Hanken Grotesk")
            self.assertIsNone(resolve_gpu_font_family("Unbundled User Font"))
        except AssetSourceUnavailable as exc:
            self.skipTest(str(exc))

    def test_synthesized_sounds_are_deterministic_wav(self):
        for voice in ("Whoosh", "Impact", "Click", "Pop", "Chime", "Riser"):
            first = _synthesize_wav(voice, 100)
            second = _synthesize_wav(voice, 100)
            self.assertEqual(first, second)
            self.assertEqual(first[:4], b"RIFF")
            self.assertEqual(first[8:12], b"WAVE")
            self.assertEqual(len(first), 44 + 4800 * 2)
            self.assertEqual(struct.unpack_from("<H", first, 22)[0], 1)
            self.assertEqual(struct.unpack_from("<I", first, 24)[0], 48000)
            self.assertEqual(struct.unpack_from("<H", first, 34)[0], 16)

    def test_srt_parse_export_round_trip(self):
        source = (
            "1\n00:00:01,000 --> 00:00:02,500\nHello world\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\nSecond cue\n"
        )
        cues = captions.parse_srt_text(source)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0]["start_ms"], 1000)
        self.assertEqual(cues[0]["end_ms"], 2500)
        self.assertEqual(cues[0]["text"], "Hello world")
        exported = captions.export_srt_text(cues)
        reparsed = captions.parse_srt_text(exported)
        self.assertEqual(
            [(x["start_ms"], x["end_ms"], x["text"]) for x in cues],
            [(x["start_ms"], x["end_ms"], x["text"]) for x in reparsed],
        )

    def test_custom_caption_preset_crud_and_word_group_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(captions, "application_data_dir", return_value=Path(temp)):
                store = captions.CaptionPresetStore()
                record = store.save(
                    "My Caption",
                    {
                        "style": {"fontFamily": "Hanken Grotesk", "fontSize": 0.05},
                        "transform": {"offsetX": 0.0, "offsetY": 0.35},
                        "keyframes": [],
                        "word_group": {"min": 1, "max": 4},
                    },
                )
                self.assertEqual(record["word_group"], {"min": 1, "max": 4})
                updated = store.update(
                    record["id"],
                    {
                        "style": {"fontFamily": "Hanken Grotesk", "fontSize": 0.06},
                        "transform": {"offsetX": 0.0, "offsetY": 0.4},
                        "keyframes": [],
                        "word_group": {"min": 2, "max": 5},
                    },
                )
                self.assertEqual(updated["word_group"], {"min": 2, "max": 5})
                renamed = store.rename(record["id"], "Renamed Caption")
                self.assertEqual(renamed["name"], "Renamed Caption")
                self.assertTrue(store.delete(record["id"]))
                self.assertEqual(store.list(), [])

    def test_mine_sound_removal_keeps_project_owned_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_wav = root / "user-sound.wav"
            with wave.open(str(input_wav), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(48000)
                handle.writeframes(b"\x00\x00" * 4800)
            with mock.patch(
                "hyperfame.modules.creative_assets.service.application_data_dir",
                return_value=root / "appdata",
            ):
                sound = import_user_sound_to_mine(input_wav)
                self.assertEqual(sound["name"], "user-sound")
                timeline = TimelineDocument(fps=30.0, duration=0.0, tracks=[], clips=[])
                project_root = root / "project"
                project_root.mkdir()
                context = _FakeProjectContext(
                    project_root,
                    {"metadata": {}, "assets": [], "timeline": timeline.to_dict()},
                )
                clip_id = add_mine_sound_to_timeline(context, sound["id"])
                self.assertTrue(clip_id)
                project_asset = next(
                    item for item in context.document["assets"]
                    if item["asset_id"].startswith("creative-mine-")
                )
                project_copy = Path(project_asset["path"])
                self.assertTrue(project_copy.is_file())
                self.assertEqual(list_mine_sounds()[0]["name"], "user-sound")
                self.assertTrue(remove_mine_sound(sound["id"]))
                self.assertFalse(Path(sound["path"]).exists())
                self.assertTrue(project_copy.is_file())

    def test_color_grading_preserves_manual_effects(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            track = TimelineTrack(name="Video", kind="video", order=0)
            manual = {"id": "concat.adjust", "params": {"exposure": 0.2}, "enabled": True}
            clip = TimelineClip(
                clip_id="clip-video-1",
                asset_id="asset-video-1",
                track_id=track.track_id,
                start=0.0,
                duration=2.0,
                source_in=0.0,
                playback_rate=1.0,
                volume=1.0,
                opacity=1.0,
                kind="video",
                label="Video",
                properties={"videoEffects": [manual]},
            )
            timeline = TimelineDocument(fps=30.0, duration=2.0, tracks=[track], clips=[clip])
            context = _FakeProjectContext(
                root,
                {"metadata": {}, "assets": [], "timeline": timeline.to_dict()},
            )
            applied = apply_color_grading_recipe(
                context,
                {"id": "test-grade", "name": "Test Grade", "adjust": {"exposure": 0.5}},
                clip_ids=["clip-video-1"],
            )
            self.assertEqual(applied, ["clip-video-1"])
            changed = TimelineDocument.from_dict(context.document["timeline"])
            effects = changed.clips[0].properties["videoEffects"]
            self.assertEqual(len(effects), 2)
            self.assertEqual(effects[0], manual)
            self.assertEqual(effects[1]["id"], "concat.adjust")
            cleared = clear_color_grading(context, ["clip-video-1"])
            self.assertEqual(cleared, ["clip-video-1"])
            restored = TimelineDocument.from_dict(context.document["timeline"])
            self.assertEqual(restored.clips[0].properties["videoEffects"], [manual])

    def test_transition_sfx_projection_is_render_only_and_local_cache_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root / ".transition-sfx-v1"
            cache.mkdir()
            (cache / "whoosh.wav").write_bytes(b"cached-wave")
            media_id = MEDIA_PREFIX + "test"
            cue_id = CUE_PREFIX + "test"
            projection = {
                "track": {"id": TRACK_ID, "kind": "audio", "name": "Transition SFX"},
                "media": [{
                    "id": media_id, "kind": "audio",
                    "path": ".transition-sfx-v1/whoosh.wav",
                }],
                "clips": [{
                    "id": cue_id, "kind": "audio", "trackId": TRACK_ID,
                    "mediaId": media_id, "start": 1.0, "duration": 0.5, "volume": 0.7,
                }],
            }
            source_manifest = {"tracks": [], "clips": [], "media": []}
            rendered = attach_render_projection(
                source_manifest, {"transition_sfx_render": projection}, root
            )
            self.assertIn("transitionSfxRender", rendered)
            self.assertNotIn("transitionSfxRender", source_manifest)
            self.assertEqual(rendered["transitionSfxRender"]["clips"][0]["id"], cue_id)
            (cache / "whoosh.wav").unlink()
            filtered = attach_render_projection(
                source_manifest, {"transition_sfx_render": projection}, root
            )
            self.assertNotIn("transitionSfxRender", filtered)

    def test_project_document_updates_support_undo_and_redo(self):
        with tempfile.TemporaryDirectory() as temp:
            context = ProjectContext(_Settings())
            project_path = Path(temp) / "project"
            context.create(project_path, "Undo Test")
            changed = copy.deepcopy(context.document)
            changed.setdefault("metadata", {})["undo_test"] = "changed"
            context.replace_document_undoable(changed, "Creative Asset Test")
            self.assertEqual(context.document["metadata"]["undo_test"], "changed")
            context.undo()
            self.assertNotIn("undo_test", context.document.get("metadata", {}))
            context.redo()
            self.assertEqual(context.document["metadata"]["undo_test"], "changed")
            context.close_project()


    def test_gpu_caption_request_accepts_all_scene_builder_cuda_models(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            track = TimelineTrack(name="Narration", kind="audio", track_id="A1", order=0)
            clip = TimelineClip(
                asset_id="audio-1", track_id="A1", start=0.0, duration=12.0,
                kind="audio", clip_id="audio-clip",
            )
            timeline = TimelineDocument(
                fps=30.0, duration=12.0, tracks=[track], clips=[clip]
            )
            context = _FakeProjectContext(
                root, {"metadata": {}, "assets": [], "timeline": timeline.to_dict()}
            )
            preset = {
                "style": {
                    "fontFamily": "Inter", "fontSize": 0.05, "fontWeight": 700,
                    "karaoke": True, "karaokeColor": "#ffffff",
                },
                "position": {"offsetX": 0.0, "offsetY": 0.35},
            }
            with mock.patch.object(captions, "builtin_caption_preset", return_value=preset), \
                    mock.patch.object(captions, "add_font_to_project"):
                for model in ("tiny", "base", "small", "medium", "large-v3", "turbo"):
                    request = captions.configure_gpu_caption_request(
                        context, "audio-clip", "cuda-caption.test", model=model
                    )
                    self.assertEqual(request["model"], model)
                    self.assertTrue(request["wordTimestamps"])

    def test_gpu_caption_request_rejects_non_scene_builder_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            track = TimelineTrack(name="Narration", kind="audio", track_id="A1", order=0)
            clip = TimelineClip(
                asset_id="audio-1", track_id="A1", start=0.0, duration=12.0,
                kind="audio", clip_id="audio-clip",
            )
            timeline = TimelineDocument(
                fps=30.0, duration=12.0, tracks=[track], clips=[clip]
            )
            context = _FakeProjectContext(
                root, {"metadata": {}, "assets": [], "timeline": timeline.to_dict()}
            )
            with self.assertRaises(ValueError):
                captions.configure_gpu_caption_request(
                    context, "audio-clip", "cuda-caption.test", model="cpu"
                )


if __name__ == "__main__":
    unittest.main()
