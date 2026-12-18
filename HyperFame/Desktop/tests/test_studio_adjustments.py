"""Integration coverage for the actual bulk-edit and GPU manifest path."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.headless_production.adjustments import (
    apply_adjustments, build_operations, catalogue, FEATURES,
)
from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest


class StudioAdjustmentTests(unittest.TestCase):
    def test_rows_have_backend_options(self):
        for feature in FEATURES:
            self.assertTrue(catalogue(feature), feature)

    def test_native_edits_survive_gpu_manifest(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = create_project(root, "adjustments")
            tracks = [TimelineTrack("Visuals", track_id="v"), TimelineTrack("Audio", kind="audio", track_id="a")]
            clips = []
            for index, kind in enumerate(("image", "image", "video", "audio")):
                name = f"{index}.{'png' if kind == 'image' else 'mp4' if kind == 'video' else 'wav'}"
                (root / name).write_bytes(b"asset")
                project["assets"].append(dict(asset_id=str(index), path=name, media_type=kind, width=1920, height=1080))
                clips.append(TimelineClip(str(index), "a" if kind == "audio" else "v",
                                          0 if kind == "audio" else index*2, 2, kind=kind, clip_id=str(index)))
            project["timeline"] = TimelineDocument(tracks=tracks, clips=clips, duration=6).to_dict()
            save_project(root, project)
            for feature, selection in [
                ("Transitions", [("concat.cross-dissolve", {"speed": 1})]),
                ("Animations", [(6, {"strength": 1}), (7, {"strength": 1})]),
                ("Canvas", [("transform", {"opacity": .8})]),
                ("Canvas Presets", [(7, {})]),
                ("Color Grading", [("concat.lut-teal-orange", {"intensity": 75})]),
                ("Visual Adjustments", [("concat.adjust", {"contrast": 15})]),
                ("Effects", [("concat.gaussian-blur", {"radius": 3})]),
            ]:
                apply_adjustments(root, project, feature, selection, True, False)
                _, project = load_project(root)
            manifest = build_concat_manifest(root, project)
            result = {clip["id"]: clip for clip in manifest["clips"]}
            self.assertEqual(result["1"]["transitionIn"]["id"], "concat.cross-dissolve")
            self.assertTrue(result["0"]["keys"])
            self.assertTrue(result["1"]["keys"])
            self.assertEqual(result["0"]["opacity"], .8)
            self.assertIn("canvasViewportV1", result["0"])
            self.assertEqual({e["id"] for e in result["0"]["videoEffects"]},
                             {"concat.lut-teal-orange", "concat.adjust", "concat.gaussian-blur"})
            self.assertFalse(result["2"].get("videoEffects"))
            self.assertFalse(result["3"].get("videoEffects"))
            self.assertNotIn("canvasPreset", result["0"])


if __name__ == "__main__":
    unittest.main()
