"""Integration coverage for the actual bulk-edit and GPU manifest path."""
from pathlib import Path
from math import isfinite
from tempfile import TemporaryDirectory
import unittest

from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.timeline import TimelineClip, TimelineDocument, TimelineTrack
from hyperfame.modules.headless_production.adjustments import (
    apply_adjustments, build_operations, catalogue, FEATURES,
    animation_category, animation_shared_controls, animation_settings,
)
from hyperfame.integrations.gpu_worker.adapter import build_concat_manifest
from hyperfame.modules.headless_production.physics_motion import PHYSICS
from hyperfame.modules.headless_production.path_motion import PATHS
from hyperfame.modules.headless_production.canvas_presets import CANVAS
from hyperfame.modules.headless_production.engine import HeadlessProductionService, project_revision, HeadlessProductionError


class StudioAdjustmentTests(unittest.TestCase):
    def test_rows_have_backend_options(self):
        for feature in FEATURES:
            self.assertTrue(catalogue(feature), feature)

    def test_supporting_media_targets_are_disjoint_for_every_visual_feature(self):
        tracks = [TimelineTrack("Visuals", track_id="v"),
                  TimelineTrack("Titles", kind="text", track_id="t"),
                  TimelineTrack("Locked", track_id="locked", locked=True),
                  TimelineTrack("Hidden", track_id="hidden", visible=False)]
        specs = [
            ("image", "image", "shot.png", {}),
            ("video", "video", "ordinary.mp4", {}),
            ("filename", "video", r"clips\s12c3.MP4", {}),
            ("role", "video", "interview.mp4", {"role": "supporting"}),
            ("still", "image", "photo.png", {"role": "supporting"}),
            ("near", "video", "S1C2_extra.mp4", {}),
            ("source", "video", "renamed.mp4", {"source_filename": "S3C7.mp4"}),
        ]
        clips, assets = [], []
        for index, (ident, kind, path, props) in enumerate(specs):
            assets.append(dict(asset_id=ident, path=path, media_type=kind))
            clips.append(TimelineClip(ident, "v", index*2, 2, kind=kind,
                                      clip_id=ident, properties=props))
            clips.append(TimelineClip("title", "t", index*2, 2, kind="text",
                                      clip_id="title-"+ident))
        for track in ("locked", "hidden"):
            clips.append(TimelineClip("filename", track, 0, 2, clip_id=track))
        project = dict(assets=assets, timeline=TimelineDocument(tracks=tracks, clips=clips).to_dict())
        for feature in FEATURES:
            if feature == "Audio Adjustments":
                continue
            row = catalogue(feature)[0]
            settings = {p["key"]: p["default"] for p in row["params"]}
            for images, videos, supporting, expected in [
                (True, False, False, {"image"}),
                (False, True, False, {"video", "near"}),
                (False, False, True, {"filename", "role", "still", "source"}),
                (True, True, True, {spec[0] for spec in specs}),
            ]:
                with self.subTest(feature=feature, images=images, videos=videos, supporting=supporting):
                    ops = build_operations(project, feature, [(row["id"], settings)],
                                           images, videos, supporting=supporting)
                    if feature == "Typography":
                        self.assertEqual({op["clipId"] for op in ops}, {"title-"+ident for ident in expected})
                    else:
                        self.assertEqual({ident for op in ops for ident in op["clipIds"]}, expected)
        with self.assertRaises(HeadlessProductionError):
            build_operations(project, "Transform", [("transform", {"opacity": .5})], False, False)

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
                ("Transform", [("transform", {"opacity": .8})]),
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


    def sample(self, root):
        project = create_project(root, "native ports")
        (root / "sample.png").write_bytes(b"asset")
        project["assets"].append(dict(asset_id="a", path="sample.png", media_type="image", width=1920, height=1080))
        project["timeline"] = TimelineDocument(
            tracks=[TimelineTrack("Visuals", track_id="v")],
            clips=[TimelineClip("a", "v", 0, 2, kind="image", clip_id="source")],
            duration=2).to_dict()
        save_project(root, project)
        return project

    def test_transitions_use_shared_duration_and_intensity(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            timeline = TimelineDocument.from_dict(project["timeline"])
            timeline.clips.extend([TimelineClip("a", "v", 2, 2, kind="image", clip_id="second"),
                                   TimelineClip("a", "v", 4, 2, kind="image", clip_id="third")])
            timeline.duration = 6
            project["timeline"] = timeline.to_dict()
            save_project(root, project)
            apply_adjustments(root, project, "Transitions",
                              [("concat.comic-cut", {}), ("concat.red-chaos", {})], True, False,
                              duration=.7, intensity=.6)
            _, project = load_project(root)
            clips = {c["id"]: c for c in build_concat_manifest(root, project)["clips"]}
            self.assertNotIn("transitionIn", clips["source"])
            for ident, preset in [("second", "concat.red-chaos"), ("third", "concat.comic-cut")]:
                transition = clips[ident]["transitionIn"]
                self.assertEqual(transition["id"], preset)
                self.assertAlmostEqual(transition["duration"], .7)
                self.assertAlmostEqual(transition["intensity"], .6)
                self.assertFalse(transition.get("params"))

    def test_canvas_background_is_independent_from_foreground_and_transform(self):
        self.assertIn("Transform", FEATURES)
        self.assertIn("Canvas Effects", FEATURES)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            t = TimelineDocument.from_dict(project["timeline"])
            t.tracks.append(TimelineTrack("Overlay", track_id="overlay", order=1))
            t.clips.append(TimelineClip("a", "overlay", 0, 2, kind="image", clip_id="overlay"))
            project["timeline"] = t.to_dict()
            save_project(root, project)
            for choice, expected in [
                (("blur", {"softness": 50}), {"kind": "blur", "amount": .5}),
                (("color", {"color": "#135ABC"}), {"kind": "color", "color": "#135abc"}),
                (("none", {}), {"kind": "none"}),
            ]:
                apply_adjustments(root, project, "Canvas Effects", [choice], True, False)
                _, project = load_project(root)
                manifest = build_concat_manifest(root, project)
                result = {c["id"]: c for c in manifest["clips"]}
                self.assertEqual(result["source"]["background"], expected)
                self.assertNotIn("background", result["overlay"])
                self.assertFalse(result["source"].get("videoEffects"))
                self.assertNotIn("canvasViewportV1", result["source"])
                self.assertEqual(result["source"].get("scale", 1), 1)
            with self.assertRaises(HeadlessProductionError):
                apply_adjustments(root, project, "Canvas Effects", [("color", {"color": "bad"})], True, False)
            apply_adjustments(root, project, "Canvas Presets", [(7, {})], True, False)
            _, project = load_project(root)
            with self.assertRaises(HeadlessProductionError):
                apply_adjustments(root, project, "Canvas Effects", [("blur", {})], True, False)

    def test_all_visual_adjustment_controls_survive_gpu_manifest(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            row = catalogue("Visual Adjustments")[0]
            settings = {spec["key"]: spec["default"] for spec in row["params"]}
            settings.update(lift=.1, gamma=.2, gain=-.1, contrast=20)
            apply_adjustments(root, project, "Visual Adjustments", [(row["id"], settings)], True, False)
            _, project = load_project(root)
            params = build_concat_manifest(root, project)["clips"][0]["videoEffects"][0]["params"]
            for key, value in settings.items():
                self.assertEqual(params[key + ".m" if key in ("lift", "gamma", "gain") else key], value)
            self.assertNotIn("lift", params)
            self.assertNotIn("gamma", params)
            self.assertNotIn("gain", params)

    def test_shared_animation_controls_and_categories(self):
        presets = catalogue("Animations")
        categories = {animation_category(row["id"]) for row in presets}
        self.assertEqual(categories, {"Basic", "Physics", "Smart Motion"})
        shared = {spec["key"]: spec["default"] for spec in animation_shared_controls()}
        shared.update(strength=.8, speed=1.2, duration=.5, intensity=.7)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            for preset in (6, 0, 9):
                settings = animation_settings(preset, shared)
                self.assertEqual(settings["strength"], .8)
                self.assertEqual(settings["speed"], 1.2)
                self.assertEqual(settings["duration"], .5)
                self.assertEqual("intensity" in settings, preset != 6)
                self.assertEqual("middleScale" in settings, preset == 9)
                apply_adjustments(root, project, "Animations", [(preset, settings)], True, False)
                _, project = load_project(root)
                keys = build_concat_manifest(root, project)["clips"][0]["keys"]
                self.assertTrue(keys)
                self.assertTrue(all(0 <= key["at"] < 1 for key in keys))
                if preset == 9:
                    self.assertLessEqual(max(key["at"] for key in keys), .5)

    def test_all_ported_motion_presets_replace_generated_keys(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            for preset in (*PHYSICS, *PATHS):
                with self.subTest(preset=preset):
                    apply_adjustments(root, project, "Animations", [(preset, {})], True, False)
                    _, project = load_project(root)
                    manifest = build_concat_manifest(root, project)
                    keys = manifest["clips"][0]["keys"]
                    self.assertTrue(keys)
                    self.assertLessEqual(len(keys), 2048)
                    self.assertEqual(len(keys), len({(k["property"], k["at"]) for k in keys}))
                    self.assertTrue(all(0 <= k["at"] < 1 and isfinite(k["value"]) for k in keys))

    def test_canvas_shared_scale_and_vertical_position_all_presets(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            for row in catalogue("Canvas Presets"):
                with self.subTest(preset=row["id"]):
                    measurements = []
                    for size, y in [(60, -.1), (60, .1), (80, .1)]:
                        apply_adjustments(root, project, "Canvas Presets",
                                          [(row["id"], {"pictureSize": size, "positionY": y})], True, False)
                        _, project = load_project(root)
                        manifest = build_concat_manifest(root, project)
                        source = next(c for c in manifest["clips"] if c["id"] == "source")
                        viewport = source["canvasViewportV1"]
                        self.assertGreaterEqual(viewport["y"]+.5-viewport["height"]/2, -1e-8)
                        self.assertLessEqual(viewport["y"]+.5+viewport["height"]/2, 1+1e-8)
                        measurements.append(viewport)
                    self.assertGreater(measurements[1]["y"], measurements[0]["y"])
                    self.assertGreater(measurements[2]["scale"], measurements[1]["scale"])

    def test_all_ported_canvas_presets_replace_and_remove_companions(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = self.sample(root)
            for preset in (*CANVAS, 7, 8):
                with self.subTest(preset=preset):
                    apply_adjustments(root, project, "Canvas Presets", [(preset, {})], True, False)
                    _, project = load_project(root)
                    manifest = build_concat_manifest(root, project)
                    source = next(c for c in manifest["clips"] if c["id"] == "source")
                    self.assertIn("canvasViewportV1", source)
                    companions = [c for c in manifest["clips"] if c.get("canvasOwner") == "source"]
                    self.assertEqual(bool(companions), preset in CANVAS)
                    if companions:
                        with self.assertRaises(HeadlessProductionError):
                            HeadlessProductionService().invoke("batch_edit", {
                                "path": str(root), "expectedRevision": project_revision(project),
                                "operations": [{"action": "bulk_animation", "mode": "apply",
                                                "presetIndex": 6, "clipIds": [companions[0]["id"]]}]})
            service=HeadlessProductionService()
            args={"path": str(root), "expectedRevision": project_revision(project),
                  "operations": [{"action": "bulk_canvas", "mode": "remove", "clipIds": ["source"]}]}
            dry=service.invoke("batch_edit", args)
            service.invoke("batch_edit", {**args, "dryRun": False,
                           "expectedCandidateRevision": dry["candidateRevision"]})
            _, project=load_project(root)
            manifest=build_concat_manifest(root, project)
            self.assertEqual(len(manifest["clips"]),1)
            self.assertNotIn("canvasViewportV1",manifest["clips"][0])


if __name__ == "__main__":
    unittest.main()
