"""Audio adjustment transaction, clip classification, and render manifest coverage."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest
from hyperfame.modules.headless_production.adjustments import apply_adjustments
from hyperfame.modules.headless_production.audio_adjustments import DEFAULT_AUDIO_SETTINGS


class StudioAudioTests(unittest.TestCase):
    def test_audio_settings_and_ducking_persist_to_gpu_manifest(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = create_project(root, "audio")
            for ident, name, kind in (
                ("support", "s12c3.MP4", "video"),
                ("visual", "S12C3-extra.mp4", "video"),
                ("narration", "voice.wav", "audio"),
                ("music", "score.wav", "audio"),
                ("sfx", "effect.wav", "audio"),
            ):
                (root / name).write_bytes(b"media")
                project["assets"].append(dict(asset_id=ident, path=name, media_type=kind))
            project["timeline"] = TimelineDocument(
                tracks=[TimelineTrack("Visual", track_id="v"),
                        TimelineTrack("Narration", kind="audio", track_id="n"),
                        TimelineTrack("Music", kind="audio", track_id="m"),
                        TimelineTrack("SFX", kind="audio", track_id="s"),
                        TimelineTrack("Locked Narration", kind="audio", track_id="l", locked=True)],
                clips=[TimelineClip("support", "v", 2, 2, clip_id="support", volume=0),
                       TimelineClip("visual", "v", 4, 2, clip_id="visual", volume=.2),
                       TimelineClip("narration", "n", 0, 2, kind="audio", clip_id="voice"),
                       TimelineClip("narration", "l", 0, 2, kind="audio", clip_id="locked"),
                       TimelineClip("music", "m", 1, 6, kind="audio", clip_id="score", source_in=3),
                       TimelineClip("sfx", "s", 0, 1, kind="audio", clip_id="sfx", volume=.7)],
            ).to_dict()
            save_project(root, project)
            settings = dict(DEFAULT_AUDIO_SETTINGS, narration=.8, supporting=.9, music=.2, ducked_music=.04)
            def apply(current, values):
                apply_adjustments(root, current, "Audio Adjustments", [("audio", values)], False, False)
                return load_project(root)[1]
            project = apply(project, settings)
            timeline = TimelineDocument.from_dict(project["timeline"])
            clips = {clip.clip_id: clip for clip in timeline.clips}
            self.assertEqual(clips["support"].volume, .9)
            self.assertEqual(clips["voice"].volume, .8)
            self.assertEqual(clips["visual"].volume, .2)
            self.assertEqual(clips["locked"].volume, 1)
            self.assertEqual(clips["sfx"].volume, .7)
            music = sorted((c for c in timeline.clips if c.track_id == "m"), key=lambda c: c.start)
            self.assertEqual([(c.start, c.duration, c.source_in, c.volume) for c in music],
                             [(1, 1, 3, .2), (2, 2, 4, .04), (4, 3, 6, .2)])
            manifest = build_concat_manifest(root, project)
            native = {c["id"]: c for c in manifest["clips"]}
            for clip in music:
                self.assertEqual(native[clip.clip_id]["volume"], clip.volume)
                self.assertEqual(native[clip.clip_id]["sourceStart"], clip.source_in)
            self.assertEqual(project["metadata"]["studio_audio_adjustments"], settings)
            project = apply(project, settings)
            self.assertEqual(len(project["timeline"]["clips"]), len(timeline.clips))
            project = apply(project, dict(settings, ducking=False))
            self.assertTrue(all(c["volume"] == .2 for c in project["timeline"]["clips"] if c["track_id"] == "m"))


if __name__ == "__main__":
    unittest.main()
