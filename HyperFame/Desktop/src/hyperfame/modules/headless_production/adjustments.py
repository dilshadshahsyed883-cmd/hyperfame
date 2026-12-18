"""Studio bulk-adjustment recipes built from the native production catalogue."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from hyperfame.core.timeline import TimelineDocument
from .physics_motion import PHYSICS
from .path_motion import PATHS
from .canvas_presets import CANVAS, is_companion, background_targets
from .engine import HeadlessProductionError, HeadlessProductionService, project_revision
from .audio_adjustments import is_supporting_clip, validate_settings

DATA = Path(__file__).with_name("data")
CAPABILITIES = json.loads((DATA / "gpu_ui_capabilities.json").read_text(encoding="utf-8"))
FEATURES = ("Transitions", "Animations", "Canvas Effects", "Transform", "Canvas Presets", "Color Grading",
            "Visual Adjustments", "Effects", "Typography", "Audio Adjustments")
MOTION = {6: "Push In", 7: "Pan Right", 8: "Fade In", 37: "Push Out", 38: "Pan Left",
          39: "Pan Up", 40: "Pan Down", 41: "Fade Out", 42: "Rotate Left",
          43: "Rotate Right", 44: "Opacity Pulse"}


def param(key, label, minimum, maximum, default, step=0.01):
    return dict(key=key, label=label, min=minimum, max=maximum, default=default, step=step)


ANIMATION_FILTERS = ("All animations", "Basic", "Physics", "Smart Motion", "Selected")


def animation_category(preset):
    if preset in MOTION:
        return "Basic"
    if preset in PHYSICS:
        return "Physics"
    if preset in PATHS:
        return "Smart Motion"
    raise HeadlessProductionError("Unknown animation preset.")


def animation_shared_controls():
    """One set of controls for all animation choices; path envelope is optional."""
    return [
        param("strength", "Strength", .1, 2, 1),
        param("speed", "Speed", .25, 3, 1),
        param("duration", "Duration (% of clip)", .1, 1, 1),
        param("intensity", "Intensity (Physics / Smart)", .2, 2, 1),
        param("startScale", "Start scale", 1, 2, 1),
        param("middleScale", "Peak scale", 1, 2, 1.12),
        param("endScale", "End scale", 1, 2, 1.04),
        param("peakTime", "Peak time", .2, .8, .5),
    ]


def animation_settings(preset, shared):
    """Send only the parameters understood by each native motion family."""
    category = animation_category(preset)
    keys = {"strength", "speed", "duration"}
    if category != "Basic":
        keys.add("intensity")
    if category == "Smart Motion":
        keys.update(("startScale", "middleScale", "endScale", "peakTime"))
    return {key: value for key, value in shared.items() if key in keys}


def canvas_shared_controls():
    return [param("pictureSize", "Scale", 40, 130, 120, 10),
            param("positionY", "Position Y (offset)", -.5, .5, 0, .1)]


def catalogue(feature):
    """Only expose presets backed by the pinned GPU contract and native editor."""
    if feature == "Audio Adjustments":
        return [dict(id="audio", name="Audio Adjustments", params=[
            param("narration", "Narration volume", 0, 1, 1),
            param("supporting", "Supporting clips volume", 0, 1, 1),
            param("music", "Background music volume", 0, 1, .15),
            param("ducked_music", "Music during supporting clips", 0, 1, .05),
        ])]
    service = HeadlessProductionService()
    if feature in ("Transitions", "Color Grading", "Effects", "Visual Adjustments"):
        provider = service._provider("effects_list")
        rows, offset = [], 0
        while offset is not None:
            page = provider({"limit": 100, "offset": offset})
            rows.extend(page["items"])
            offset = page["nextOffset"]
        allowed = {
            "Transitions": set(CAPABILITIES["transitions"]),
            "Color Grading": {k for k in CAPABILITIES["video_effects"] if k.startswith("concat.lut-")},
            "Effects": set(CAPABILITIES["video_effects"]) - {"concat.adjust"} -
                       {k for k in CAPABILITIES["video_effects"] if k.startswith("concat.lut-")},
            "Visual Adjustments": {"concat.adjust"},
        }[feature]
        result = [r for r in rows if r["id"] in allowed]
        for row in result:
            # The native batch API accepts numeric parameters only.
            row["params"] = [p for p in row["params"] if all(
                isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool)
                for k in ("min", "max", "default")) and p.get("type") != "curve"]
        return result
    if feature == "Animations":
        return [dict(id=i, name=name, params=[param("strength", "Strength", .1, 2, 1),
                    param("speed", "Speed", .25, 3, 1), param("duration", "Duration fraction", .1, 1, .1 if i == 41 else 1)]) for i, name in MOTION.items()] + [dict(id=i, name=name, params=[
            param("strength", "Strength", .1, 2, 1), param("duration", "Duration fraction", .1, 1, 1),
            param("speed", "Speed", .25, 3, 1), param("intensity", "Intensity", .2, 2, 1)])
            for i, (name, _) in PHYSICS.items()] + [dict(id=i, name=name, params=[
            param("startScale", "Start scale", 1, 2, 1), param("middleScale", "Peak scale", 1, 2, 1.12),
            param("endScale", "End scale", 1, 2, 1.04), param("peakTime", "Peak time", .2, .8, .5),
            param("strength", "Strength", 0, 2, .65), param("speed", "Speed", .25, 3, 1),
            param("intensity", "Intensity", .2, 2, 1), param("duration", "Duration fraction", .1, 1, 1)]) for i, name in PATHS.items()]
    if feature == "Canvas Effects":
        return [
            dict(id="none", name="None", params=[]),
            dict(id="blur", name="Blur", params=[param("softness", "Softness (%)", 0, 100, 50, 1)]),
            dict(id="color", name="Solid color", params=[dict(key="color", label="Background color",
                                                               type="color", default="#ffffff")]),
        ]
    if feature in ("Transform", "Canvas"):  # Canvas was the former Transform row.
        return [dict(id="transform", name="Transform", params=[
            param("scale", "Scale", .05, 8, 1), param("x", "Horizontal", -1, 1, 0),
            param("y", "Vertical", -1, 1, 0), param("rotation", "Rotation", -180, 180, 0),
            param("opacity", "Opacity", 0, 1, 1)])]
    if feature == "Canvas Presets":
        return [dict(id=7, name="Cinema Frame", params=canvas_shared_controls()),
                dict(id=8, name="Editorial Panel", params=canvas_shared_controls())] + [
                    dict(id=i, name=config[0], params=canvas_shared_controls())
                    for i, config in CANVAS.items()]
    if feature == "Typography":
        return [dict(id="style", name="Existing titles and captions", params=[
            param("size", "Font size (px)", 12, 300, 54, 1),
            param("fontWeight", "Font weight", 100, 900, 600, 100)])]
    raise HeadlessProductionError("Unknown adjustment feature.")


def build_operations(project, feature, selections, images, videos, *, supporting=False, duration=.5, intensity=1):
    if feature == "Audio Adjustments":
        if len(selections) != 1 or selections[0][0] != "audio":
            raise HeadlessProductionError("Configure audio controls first.")
        return [dict(action="studio_audio_adjustment", settings=validate_settings(selections[0][1]))]
    if not (images or videos or supporting):
        raise HeadlessProductionError("Select Images, Videos or Supporting Clips.")
    choices = {row["id"]: row for row in catalogue(feature)}
    if not selections or any(key not in choices for key, _ in selections):
        raise HeadlessProductionError("Select a supported preset or control.")
    if feature in ("Transform", "Canvas", "Visual Adjustments", "Typography") and not any(settings for _, settings in selections):
        raise HeadlessProductionError("Check at least one parameter to change.")
    timeline = TimelineDocument.from_dict(project["timeline"])
    tracks = {t.track_id: t for t in timeline.tracks}
    assets = {str(asset.get("asset_id", asset.get("id"))): asset for asset in project.get("assets", [])}

    def selected(clip):
        if clip.kind not in {"image", "video"} or is_companion(clip):
            return False
        if is_supporting_clip(clip, assets.get(clip.asset_id, {})):
            return supporting
        return images if clip.kind == "image" else videos

    visual = sorted((c for c in timeline.clips if selected(c) and
                     not getattr(tracks[c.track_id], "locked", False) and
                     getattr(tracks[c.track_id], "visible", True)),
                    key=lambda c: (c.start, c.track_id, c.clip_id))
    if not visual:
        raise HeadlessProductionError("No matching clips in the selected media categories.")
    ids = [c.clip_id for c in visual]
    if feature == "Canvas Effects":
        eligible = background_targets(timeline)
        ids = [clip_id for clip_id in ids if clip_id in eligible]
        if not ids:
            raise HeadlessProductionError("No eligible main-lane media; Canvas Preset and overlay clips are protected.")
    if feature == "Typography":
        settings = selections[0][1]
        result = []
        for clip in timeline.clips:
            if clip.kind != "text" or tracks[clip.track_id].locked or not tracks[clip.track_id].visible or not any(c.start < clip.end and clip.start < c.end for c in visual):
                continue
            style = deepcopy(clip.properties.get("textStyle", clip.properties.get("style", {})))
            if not isinstance(style, dict):
                raise HeadlessProductionError("Invalid existing title style.")
            style.update(settings)
            result.append(dict(action="clip_update", clipId=clip.clip_id,
                               properties={"style": style, "textStyle": style}))
        if not result:
            raise HeadlessProductionError("No existing titles/captions overlap the selected media.")
        return result
    groups = [[] for _ in selections]
    for index, clip_id in enumerate(ids):
        groups[index % len(groups)].append(clip_id)
    operations = []
    for index, (preset, settings) in enumerate(selections):
        # Effects can be combined; alternative motion, canvas, transition and LUT
        # presets are distributed in stable timeline order.
        group = ids if feature in ("Effects", "Visual Adjustments", "Transform", "Canvas") else groups[index]
        if not group:
            continue
        operation = dict(clipIds=group, mode="apply", settings=settings)
        if feature == "Transitions":
            operation.update(action="bulk_transition", presetId=preset,
                             duration=duration, intensity=intensity)
        elif feature == "Animations":
            operation.update(action="bulk_animation", presetIndex=preset)
        elif feature == "Canvas Presets":
            operation.update(action="bulk_canvas", presetNumber=preset)
        elif feature == "Canvas Effects":
            operation.update(action="bulk_adjustment", mode="background", presetId=preset)
        elif feature in ("Transform", "Canvas"):
            operation.update(action="bulk_adjustment", mode="set")
        elif feature in ("Color Grading", "Visual Adjustments"):
            operation.update(action="bulk_color_grade", presetId=preset)
        else:
            operation.update(action="bulk_effects", presetId=preset)
        operations.append(operation)
    return operations


def apply_adjustments(root, project, feature, selections, images, videos, **options):
    """Use the same revision-bound dry-run/commit transaction as Headless MCP."""
    service = HeadlessProductionService()
    args = dict(path=str(root), expectedRevision=project_revision(project),
                operations=build_operations(project, feature, selections, images, videos, **options))
    dry = service.invoke("batch_edit", {**args, "dryRun": True})
    return service.invoke("batch_edit", {**args, "dryRun": False,
                          "expectedCandidateRevision": dry["candidateRevision"]})
