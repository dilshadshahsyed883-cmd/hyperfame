from __future__ import annotations

import json
import pytest
from pathlib import Path

from hyperfame.core.project import create_project, load_project, save_project
from hyperfame.core.timeline import TimelineDocument
from hyperfame.core.timeline_ops import add_track
from hyperfame.modules.headless_production.engine import (
    HeadlessProductionError,
    HeadlessProductionService,
    project_revision,
)


def make_project(tmp_path):
    root = tmp_path / "Headless Test"
    project = create_project(root, "Headless Test")
    timeline = TimelineDocument.from_dict(project["timeline"])
    track = add_track(timeline, "Video 1", kind="video")
    project["assets"] = [{
        "asset_id": "asset-video-1",
        "filename": "sample.mp4",
        "media_type": "video",
        "duration": 12.0,
        "width": 1920,
        "height": 1080,
    }]
    project["timeline"] = timeline.to_dict()
    save_project(root, project)
    return root


def test_native_clip_crud_and_revision_guard(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)

    added = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": revision,
        "assetId": "asset-video-1",
        "trackId": project["timeline"]["tracks"][0]["track_id"],
        "start": 0, "duration": 8,
    })
    clip_id = added["result"]["createdId"]

    _, updated = load_project(root)
    assert project_revision(updated) == added["revision"]
    moved = service.invoke("clips_move", {
        "path": str(root), "expectedRevision": added["revision"],
        "clipId": clip_id, "start": 2,
    })
    assert moved["success"] is True

    _, current = load_project(root)
    try:
        service.invoke("clip_update", {
            "path": str(root), "expectedRevision": added["revision"],
            "clipId": clip_id, "label": "stale",
        })
    except HeadlessProductionError as exc:
        assert "Revision conflict" in str(exc)
    else:
        raise AssertionError("stale revision must be rejected")


def test_batch_dry_run_commit_and_undo_redo(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)

    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": True,
        "operations": [{
            "action": "clip_add", "assetId": "asset-video-1",
            "trackId": track_id, "start": 0, "duration": 6,
        }],
    })
    assert dry["dryRun"] is True
    assert dry["candidateRevision"] != revision
    _, unchanged = load_project(root)
    assert project_revision(unchanged) == revision

    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"],
        "operations": [{
            "action": "clip_add", "assetId": "asset-video-1",
            "trackId": track_id, "start": 0, "duration": 6,
        }],
    })
    assert committed["success"] is True
    assert committed["revision"] == dry["candidateRevision"]
    _, persisted = load_project(root)
    assert project_revision(persisted) == committed["revision"]

    undone = service.invoke("edit_undo", {
        "path": str(root), "expectedRevision": committed["revision"],
    })
    _, after_undo = load_project(root)
    assert after_undo["timeline"]["clips"] == []

    redone = service.invoke("edit_redo", {
        "path": str(root), "expectedRevision": undone["revision"],
    })
    _, after_redo = load_project(root)
    assert len(after_redo["timeline"]["clips"]) == 1
    assert redone["revision"] == project_revision(after_redo)


def test_batch_failure_does_not_persist_partial_work(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)
    track_id = project["timeline"]["tracks"][0]["track_id"]

    try:
        service.invoke("batch_edit", {
            "path": str(root), "expectedRevision": revision, "dryRun": False,
            "expectedCandidateRevision": "not-the-candidate",
            "operations": [
                {"action": "track_add", "name": "Overlay", "kind": "overlay"},
                {"action": "unknown_edit"},
            ],
        })
    except HeadlessProductionError:
        pass
    else:
        raise AssertionError("invalid batch operation must fail")

    _, unchanged = load_project(root)
    assert project_revision(unchanged) == revision
    assert len(unchanged["timeline"]["tracks"]) == 1


def test_compound_groups_support_nested_move_retime_and_ungroup(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)

    operations = [
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 0, "duration": 2},
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 3, "duration": 2},
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 6, "duration": 2},
    ]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "operations": operations,
    })
    created = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": operations,
    })
    _, project = load_project(root)
    clip_ids = [clip["clip_id"] for clip in project["timeline"]["clips"]]

    group_ops = [
        {"action": "compound_group_create", "groupId": "inner",
         "name": "Two-shot group", "clipIds": clip_ids[:2]},
        {"action": "compound_group_create", "groupId": "outer",
         "name": "Sequence", "clipIds": [clip_ids[2]], "childGroupIds": ["inner"]},
    ]
    group_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": created["revision"],
        "operations": group_ops,
    })
    grouped = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": created["revision"], "dryRun": False,
        "expectedCandidateRevision": group_dry["candidateRevision"],
        "operations": group_ops,
    })
    move_ops = [{"action": "compound_group_move", "groupId": "outer", "start": 10}]
    move_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": grouped["revision"], "operations": move_ops,
    })
    moved = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": grouped["revision"], "dryRun": False,
        "expectedCandidateRevision": move_dry["candidateRevision"], "operations": move_ops,
    })
    retime_ops = [{"action": "compound_group_retime", "groupId": "outer", "factor": 2}]
    retime_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": moved["revision"], "operations": retime_ops,
    })
    retimed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": moved["revision"], "dryRun": False,
        "expectedCandidateRevision": retime_dry["candidateRevision"], "operations": retime_ops,
    })
    _, project = load_project(root)
    clips = sorted(project["timeline"]["clips"], key=lambda clip: clip["start"])
    assert [clip["start"] for clip in clips] == [10, 16, 22]
    assert all(clip["duration"] == 4 for clip in clips)
    assert len(project["metadata"]["compound_groups"]["outer"]["child_group_ids"]) == 1

    ungroup_ops = [{"action": "compound_group_ungroup", "groupId": "outer"}]
    ungroup_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": retimed["revision"], "operations": ungroup_ops,
    })
    ungrouped = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": retimed["revision"], "dryRun": False,
        "expectedCandidateRevision": ungroup_dry["candidateRevision"], "operations": ungroup_ops,
    })
    _, project = load_project(root)
    assert "outer" not in project["metadata"]["compound_groups"]
    assert project["metadata"]["compound_groups"]["inner"]["parent_group_id"] is None
    assert len(project["timeline"]["clips"]) == 3

    remove_ops = [{"action": "clips_remove", "groupId": "inner"}]
    remove_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": ungrouped["revision"], "operations": remove_ops,
    })
    removed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": ungrouped["revision"], "dryRun": False,
        "expectedCandidateRevision": remove_dry["candidateRevision"], "operations": remove_ops,
    })
    _, project = load_project(root)
    assert [clip["clip_id"] for clip in project["timeline"]["clips"]] == [clip_ids[2]]
    assert project["metadata"]["compound_groups"] == {}
    assert set(removed["operations"][0]["removedIds"]) == set(clip_ids[:2])


def test_native_batch_presets_adjustment_motion_effects_and_transition(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    add_ops = [
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 0, "duration": 2},
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 2, "duration": 2},
    ]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "operations": add_ops,
    })
    added = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": add_ops,
    })
    _, project = load_project(root)
    clip_ids = [clip["clip_id"] for clip in project["timeline"]["clips"]]

    operations = [
        {"action": "bulk_adjustment", "mode": "set", "clipIds": clip_ids,
         "settings": {"scale": 1.5, "rotation": 10, "opacity": 0.8, "flip_h": True}},
        {"action": "bulk_animation", "mode": "apply", "clipIds": [clip_ids[0]],
         "presetIndex": 6, "settings": {"strength": 1.0}},
        {"action": "bulk_effects", "mode": "apply", "clipIds": [clip_ids[0]],
         "presetId": "concat.exposure", "settings": {"stops": 0.5}},
        {"action": "bulk_transition", "mode": "apply", "clipIds": [clip_ids[1]],
         "presetId": "concat.diagonal-wipe", "duration": 0.5, "intensity": 0.7,
         "settings": {"direction": 2}},
        {"action": "bulk_canvas", "mode": "apply", "clipIds": [clip_ids[0]],
         "presetNumber": 1, "settings": {"pictureSize": 90}},
    ]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "operations": operations,
    })
    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": operations,
    })
    assert committed["revision"] == dry["candidateRevision"]

    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    first_native = clips[clip_ids[0]]["properties"]["concat_native_clip"]
    second_native = clips[clip_ids[1]]["properties"]["concat_native_clip"]
    assert first_native["scale"] == 1.5
    assert first_native["rotation"] == 10
    assert first_native["opacity"] == 0.8
    assert first_native["flipH"] is True
    assert first_native["keys"][0]["property"] == "scale"
    assert first_native["videoEffects"][0]["id"] == "concat.exposure"
    assert first_native["canvasPreset"]["presetNumber"] == 1
    assert second_native["transitionIn"]["id"] == "concat.diagonal-wipe"
    assert second_native["transitionIn"]["duration"] == 0.5


def test_bulk_target_filter_and_headless_selection_rejection(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    add_ops = [{"action": "clip_add", "assetId": "asset-video-1",
                "trackId": track_id, "start": 0, "duration": 2}]
    dry = service.invoke("batch_edit", {"path": str(root), "expectedRevision": revision, "operations": add_ops})
    added = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": add_ops,
    })
    filter_op = [{"action": "bulk_adjustment", "mode": "set",
                  "target": {"kind": "video", "trackId": track_id},
                  "settings": {"scale": 1.2}}]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "operations": filter_op,
    })
    assert dry["operations"][0]["changedCount"] == 1
    with pytest.raises(HeadlessProductionError, match="no GUI selection"):
        service.invoke("batch_edit", {
            "path": str(root), "expectedRevision": added["revision"],
            "operations": [{
                "action": "bulk_adjustment", "mode": "set",
                "target": {"kind": "video", "selectedOnly": True},
                "settings": {"scale": 1.2},
            }],
        })


def test_generated_title_caption_and_effect_ids_are_batch_deterministic(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)
    operations = [
        {"action": "title_add", "start": 0, "duration": 2, "text": "Main title"},
        {"action": "captions_add", "cues": [
            {"start": 0, "end": 1, "text": "First cue"},
            {"start": 1, "end": 2, "text": "Second cue"},
        ]},
        {"action": "effect_layer_add", "start": 0, "duration": 2,
         "effect": "concat.vignette", "settings": {"amount": 0.2}},
    ]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "operations": operations,
    })
    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": operations,
    })
    assert committed["revision"] == dry["candidateRevision"]
    _, project = load_project(root)
    assert len(project["timeline"]["clips"]) == 4
    assert len({clip["clip_id"] for clip in project["timeline"]["clips"]}) == 4
    effect_clip = next(clip for clip in project["timeline"]["clips"] if clip["kind"] == "overlay")
    assert effect_clip["properties"]["concat_native_clip"]["videoEffects"][0]["id"] == "concat.vignette"
    assert service.invoke("timeline_validate", {"path": str(root)})["valid"] is True


def test_shared_project_revision_and_persistence_services_are_used(tmp_path):
    import json
    from hashlib import sha256
    from pathlib import Path

    from hyperfame.core.project import load_project, save_project
    from hyperfame.modules.headless_production.engine import HeadlessMCPError

    class FakeRevisions:
        def read(self, project_path, document):
            payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            return sha256(payload).hexdigest()

        def validate(self, project_path, document, expected):
            actual = self.read(project_path, document)
            if not expected or expected != actual:
                raise HeadlessMCPError("conflict", f"revision conflict: {actual}")
            return actual

        def after_mutation(self, project_path, document):
            return self.read(project_path, document)

    class Session:
        def __init__(self, path, document, saved_revision):
            self.path = path
            self.document = document
            self.saved_revision = saved_revision

    class FakeProjects:
        def __init__(self, revisions):
            self.revisions = revisions
            self.sessions = {}

        def _session(self, path):
            key = str(Path(path).resolve())
            if key not in self.sessions:
                raise HeadlessMCPError("not_found", "project session not open")
            return self.sessions[key]

        def get(self, path):
            session = self._session(path)
            return {"path": str(session.path), "project": session.document,
                    "revision": self.revisions.read(path, session.document)}

        def open(self, path):
            root, project = load_project(path)
            key = str(root.resolve())
            self.sessions[key] = Session(root, project, self.revisions.read(root, project))
            return {"path": str(root), "project_id": project["project_id"]}

        def save(self, path):
            session = self._session(path)
            root, disk = load_project(path)
            self.revisions.validate(root, disk, session.saved_revision)
            save_project(root, session.document)
            _, saved = load_project(root)
            session.document = saved
            session.saved_revision = self.revisions.read(root, saved)
            return {"path": str(root), "revision": session.saved_revision}

    class FakeWorkspace:
        def __init__(self, root):
            self.authorized_roots = (str(root.resolve()),)

        def resolve(self, path):
            resolved = Path(path).resolve()
            if not any(resolved == Path(item) or resolved.is_relative_to(Path(item))
                       for item in self.authorized_roots):
                raise HeadlessMCPError("unauthorized_path", "outside workspace")
            return resolved

    class Services:
        pass

    root = make_project(tmp_path)
    services = Services()
    services.revisions = FakeRevisions()
    services.projects = FakeProjects(services.revisions)
    services.workspace = FakeWorkspace(tmp_path)
    service = HeadlessProductionService(services)

    inspected = service.invoke("timeline_read", {"path": str(root)})
    track_id = inspected["tracks"][0]["track_id"]
    added = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": inspected["revision"],
        "assetId": "asset-video-1", "trackId": track_id,
        "start": 0, "duration": 4,
    })
    assert added["revision"] == services.projects.get(str(root))["revision"]

    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"],
        "operations": [{"action": "clip_update",
                        "clipId": added["result"]["createdId"], "label": "Shared services"}],
    })
    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"],
        "operations": [{"action": "clip_update",
                        "clipId": added["result"]["createdId"], "label": "Shared services"}],
    })
    assert committed["revision"] == services.projects.get(str(root))["revision"]
    _, disk_project = load_project(root)
    assert disk_project["timeline"]["clips"][0]["label"] == "Shared services"


def test_register_tools_uses_agent_one_registry_contract_and_skips_missing_providers():
    from hyperfame.modules.headless_production.engine import (
        PROVIDER_REQUIRED_TOOLS, TOOL_NAMES, register_tools,
    )

    class FakeRegistry:
        def __init__(self):
            self.tools = {}

        def register(self, name, description, handler, input_schema):
            assert name not in self.tools
            self.tools[name] = {
                "description": description, "handler": handler,
                "input_schema": input_schema,
            }

    class FakeServices:
        capabilities = []

    registry = FakeRegistry()
    services = FakeServices()
    registered = register_tools(registry, services)

    assert len(TOOL_NAMES) == 46
    assert len(registered) == 46
    assert set(registered) == set(TOOL_NAMES) - PROVIDER_REQUIRED_TOOLS
    assert set(registry.tools) == set(registered)
    assert set(services.capabilities) == set(registered)


def test_native_clip_speed_transform_frame_mask_stabilization_and_keys(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)

    first = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": revision,
        "assetId": "asset-video-1", "trackId": track_id,
        "start": 0, "duration": 2,
    })
    second = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": first["revision"],
        "assetId": "asset-video-1", "trackId": track_id,
        "start": 2, "duration": 2,
    })
    clip_id = first["result"]["createdId"]

    speed = service.invoke("clip_speed", {
        "path": str(root), "expectedRevision": second["revision"],
        "clipId": clip_id, "speed": 0.5,
    })
    transformed = service.invoke("clip_transform", {
        "path": str(root), "expectedRevision": speed["revision"],
        "clipId": clip_id,
        "transform": {"scale": 1.4, "x": 0.1, "flip_h": True},
    })
    framed = service.invoke("clip_frame", {
        "path": str(root), "expectedRevision": transformed["revision"],
        "clipId": clip_id, "mode": "fill", "focalX": 1.0, "focalY": 0.5,
    })
    keyed = service.invoke("keyframe_set", {
        "path": str(root), "expectedRevision": framed["revision"],
        "clipId": clip_id, "property": "rotation", "at": 0.5,
        "value": 15, "interpolation": "ease-in-out",
    })
    masked = service.invoke("clip_mask", {
        "path": str(root), "expectedRevision": keyed["revision"],
        "clipId": clip_id,
        "mask": {"shape": "rectangle", "width": 0.8, "height": 0.5,
                 "roundness": 0.2, "feather": 0.1},
    })
    stabilized = service.invoke("clip_stabilize", {
        "path": str(root), "expectedRevision": masked["revision"],
        "clipId": clip_id, "enabled": True,
        "settings": {"smoothness": 0.5, "maxZoom": 1.2},
    })
    effect_key = service.invoke("effect_key_set", {
        "path": str(root), "expectedRevision": stabilized["revision"],
        "clipId": clip_id, "effect": "concat.exposure", "key": "stops",
        "at": 0.5, "value": 0.8,
    })
    background = service.invoke("timeline_background", {
        "path": str(root), "expectedRevision": effect_key["revision"],
        "background": {"kind": "color", "color": "#102030"},
    })

    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    first_clip = clips[clip_id]
    second_clip = next(clip for clip in clips.values() if clip["clip_id"] != clip_id)
    native = first_clip["properties"]["concat_native_clip"]
    assert first_clip["duration"] == 4
    assert second_clip["start"] == 4
    assert native["speed"] == 0.5
    assert native["scale"] == 1.4
    assert native["flipH"] is True
    assert any(key["property"] == "offsetX" for key in native["keys"])
    assert any(key["property"] == "rotation" and key["at"] == 0.5 for key in native["keys"])
    assert native["mask"]["shape"] == "rectangle"
    assert native["stabilize"]["maxZoom"] == 1.2
    assert native["videoEffects"][0]["keys"]["stops"][0]["value"] == 0.8
    assert project["metadata"]["timeline_background"]["color"] == "#102030"
    assert background["success"] is True


def test_removing_generated_motion_preserves_later_authored_keyframes(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    added = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": revision,
        "assetId": "asset-video-1", "trackId": track_id,
        "start": 0, "duration": 2,
    })
    clip_id = added["result"]["createdId"]
    motion = [{"action": "bulk_animation", "mode": "apply",
               "clipIds": [clip_id], "presetIndex": 6}]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "operations": motion,
    })
    applied = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": motion,
    })
    authored = service.invoke("keyframe_set", {
        "path": str(root), "expectedRevision": applied["revision"],
        "clipId": clip_id, "property": "scale", "at": 0.5, "value": 1.7,
    })
    remove = [{"action": "bulk_animation", "mode": "remove", "clipIds": [clip_id]}]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": authored["revision"], "operations": remove,
    })
    service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": authored["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": remove,
    })

    _, project = load_project(root)
    clip = project["timeline"]["clips"][0]
    native_keys = clip["properties"]["concat_native_clip"]["keys"]
    assert [(key["property"], key["at"], key["value"]) for key in native_keys] == [
        ("scale", 0.5, 1.7)
    ]
    assert "headless_generated_motion" not in clip["properties"]


def test_ripple_trim_and_compound_move_are_atomic(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    operations = [
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 0, "duration": 2},
        {"action": "clip_add", "assetId": "asset-video-1", "trackId": track_id,
         "start": 2, "duration": 2},
    ]
    dry = service.invoke("batch_edit", {"path": str(root), "expectedRevision": revision, "operations": operations})
    added = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": operations,
    })
    _, project = load_project(root)
    clip_ids = [clip["clip_id"] for clip in project["timeline"]["clips"]]

    extended = service.invoke("clip_trim", {
        "path": str(root), "expectedRevision": added["revision"],
        "clipId": clip_ids[0], "edge": "end", "delta": 1, "ripple": True,
    })
    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    assert clips[clip_ids[0]]["duration"] == 3
    assert clips[clip_ids[1]]["start"] == 3

    shortened = service.invoke("clip_trim", {
        "path": str(root), "expectedRevision": extended["revision"],
        "clipId": clip_ids[0], "edge": "end", "delta": -1, "ripple": True,
    })
    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    assert clips[clip_ids[0]]["duration"] == 2
    assert clips[clip_ids[1]]["start"] == 2

    start_trim = service.invoke("clip_trim", {
        "path": str(root), "expectedRevision": shortened["revision"],
        "clipId": clip_ids[0], "edge": "start", "delta": 0.5, "ripple": True,
    })
    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    assert clips[clip_ids[0]]["start"] == 0.5
    assert clips[clip_ids[0]]["start"] + clips[clip_ids[0]]["duration"] == 2
    assert clips[clip_ids[1]]["start"] == 2

    group_ops = [{"action": "compound_group_create", "groupId": "adjacent",
                  "clipIds": clip_ids}]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": start_trim["revision"], "operations": group_ops,
    })
    grouped = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": start_trim["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": group_ops,
    })
    move_ops = [{"action": "compound_group_move", "groupId": "adjacent", "start": 1}]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": grouped["revision"], "operations": move_ops,
    })
    moved = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": grouped["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": move_ops,
    })
    _, project = load_project(root)
    clips = {clip["clip_id"]: clip for clip in project["timeline"]["clips"]}
    assert clips[clip_ids[0]]["start"] == 1
    assert clips[clip_ids[1]]["start"] == 2.5
    assert moved["success"] is True


def test_bulk_animation_in_out_creates_native_phase_keyframes(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    added = service.invoke("clip_add", {
        "path": str(root), "expectedRevision": revision,
        "assetId": "asset-video-1", "trackId": track_id,
        "start": 0, "duration": 2,
    })
    clip_id = added["result"]["createdId"]
    operations = [{
        "action": "bulk_animation", "mode": "in_out", "clipIds": [clip_id],
        "settings": {
            "in": {"presetIndex": 8, "durationSeconds": 0.5},
            "out": {"presetIndex": 41, "durationSeconds": 0.5},
        },
    }]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "operations": operations,
    })
    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": operations,
    })
    _, project = load_project(root)
    clip = project["timeline"]["clips"][0]
    keys = clip["properties"]["concat_native_clip"]["keys"]
    opacity_keys = [key for key in keys if key["property"] == "opacity"]
    assert len(opacity_keys) == 4
    assert opacity_keys[0]["at"] == 0
    assert opacity_keys[-1]["at"] == 1
    assert committed["revision"] == dry["candidateRevision"] or committed["success"] is True


def test_native_catalogues_expose_upstream_caption_overlay_sfx_and_recipe_data(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = make_project(tmp_path)
    service = HeadlessProductionService()

    captions = service.invoke("preset_catalogue", {
        "path": str(root), "family": "caption", "includeSettings": True,
    })
    assert captions["total"] == 9
    assert captions["items"][0]["id"].startswith("cuda-caption.")
    assert "style" in captions["items"][0]

    overlays = service.invoke("preset_catalogue", {
        "path": str(root), "family": "overlay-asset", "limit": 100,
    })
    assert overlays["total"] >= 30
    assert sum(item["availability"] == "bundled" for item in overlays["items"]) == overlays["total"]
    assert all(item["availability"] == "bundled" for item in overlays["items"])

    sfx = service.invoke("preset_catalogue", {
        "path": str(root), "family": "sfx", "limit": 100,
    })
    assert sfx["total"] >= 50
    assert any(item["id"] == "sfx.click" for item in sfx["items"])

    recipes = service.invoke("preset_catalogue", {
        "path": str(root), "family": "editing-template", "includeSettings": True,
    })
    assert recipes["total"] >= 8
    assert any(item["name"] == "Documentary" for item in recipes["items"])


def test_native_sfx_prepare_generates_portable_wav_and_favourites(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = make_project(tmp_path)
    service = HeadlessProductionService()

    prepared = service.invoke("sfx_library", {
        "path": str(root), "mode": "prepare", "id": "sfx.click", "confirm": True,
    })
    audio = Path(prepared["path"])
    assert audio.is_file()
    assert audio.read_bytes().startswith(b"RIFF")
    assert prepared["format"].startswith("WAV PCM ")

    favourite = service.invoke("sfx_library", {
        "path": str(root), "mode": "favorite", "id": "sfx.click",
        "favorite": True, "confirm": True,
    })
    assert favourite["favorite"] is True
    catalogue = service.invoke("preset_catalogue", {
        "path": str(root), "family": "sfx",
    })
    assert next(item for item in catalogue["items"] if item["id"] == "sfx.click")["favorite"] is True


def test_overlay_asset_prepare_creates_real_png_and_project_media_record(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)
    prepared = service.invoke("overlay_asset_prepare", {
        "path": str(root), "expectedRevision": revision, "confirm": True,
        "id": "test-gradient", "name": "Test Gradient", "width": 128, "height": 64,
        "gradient": {"from": "#102030", "to": "#f0e0d0", "angle": 45},
    })
    asset = prepared["result"]["asset"]
    image = Path(asset["path"])
    assert image.is_file()
    assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    _, updated = load_project(root)
    assert any(row["asset_id"] == "test-gradient" for row in updated["assets"])
    assert prepared["revision"] == project_revision(updated)


def test_caption_preset_save_apply_and_caption_configure_are_revision_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)
    title = service.invoke("title_add", {
        "path": str(root), "expectedRevision": revision,
        "text": "Original words", "start": 0, "duration": 2,
        "style": {"fontFamily": "Hanken Grotesk", "fontSize": 0.08, "color": "#ffffff"},
    })
    clip_id = title["result"]["createdId"]
    saved = service.invoke("caption_preset_library", {
        "path": str(root), "expectedRevision": title["revision"],
        "mode": "save", "name": "Test Caption", "sourceClipId": clip_id, "confirm": True,
    })
    preset_id = saved["preset"]["id"]
    _, unchanged = load_project(root)
    assert project_revision(unchanged) == title["revision"]

    applied = service.invoke("caption_preset_library", {
        "path": str(root), "expectedRevision": title["revision"],
        "mode": "apply", "id": preset_id, "clipIds": [clip_id], "confirm": True,
    })
    assert applied["success"] is True

    _, current = load_project(root)
    caption_config = service.invoke("caption_configure", {
        "path": str(root), "expectedRevision": project_revision(current),
        "presetId": "cuda-caption.bold-highlight",
    })
    assert caption_config["success"] is True
    _, final_project = load_project(root)
    final_clip = final_project["timeline"]["clips"][0]
    assert final_clip["properties"]["text"] == "Original words"
    assert final_clip["properties"]["style"]["fontFamily"] == "Hanken Grotesk"


def test_smart_template_library_validates_recipe_before_saving(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    revision = project_revision(project)
    saved = service.invoke("smart_template_library", {
        "path": str(root), "expectedRevision": revision,
        "mode": "save", "name": "Headless Test Recipe", "confirm": True,
        "recipe": {"operations": [{"action": "title_add", "text": "Template title"}]},
    })
    assert saved["saved"] is True
    catalogue = service.invoke("preset_catalogue", {
        "path": str(root), "family": "editing-template", "includeSettings": True,
    })
    custom = next(item for item in catalogue["items"] if item["id"] == "Headless Test Recipe")
    assert custom["custom"] is True
    assert custom["operationCount"] == 1


def test_overlay_asset_prepare_materializes_upstream_cc0_png(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    prepared = service.invoke("overlay_asset_prepare", {
        "path": str(root), "expectedRevision": project_revision(project),
        "confirm": True, "id": "soft-vignette",
    })
    asset = prepared["result"]["asset"]
    assert asset["license"] == "CC0-1.0"
    assert Path(asset["path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert asset["width"] == 512
    assert asset["height"] == 288


def test_effects_list_exposes_complete_native_package_catalogue_and_lut_data(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    service = HeadlessProductionService()

    catalogue = service.invoke("effects_list", {"limit": 100})
    all_items = list(catalogue["items"])
    while catalogue["nextOffset"] is not None:
        page = service.invoke("effects_list", {
            "limit": 100, "offset": catalogue["nextOffset"],
        })
        all_items.extend(page["items"])
        catalogue = page

    effect_items = [item for item in all_items if item["source"] != "upstream-cinematic-lut"]
    assert catalogue["total"] == 211
    assert catalogue["importedEffectManifests"] == 201
    assert catalogue["cinematicLutCount"] == 10
    assert catalogue["catalogueComplete"] is True
    assert catalogue["gpuVerified"] is False
    assert len(effect_items) == 201
    assert len({item["id"] for item in effect_items}) == 201
    for effect_id in (
        "concat.gaussian-blur", "concat.film-grain", "concat.chromatic-aberration",
        "concat.exposure", "concat.curves", "concat.contrast-pop",
        "concat.classic-chrome", "concat.deep", "concat.dissolve",
        "concat.echo", "concat.fade-black", "concat.halftone",
    ):
        assert any(item["id"] == effect_id for item in effect_items)

    transitions = service.invoke("effects_list", {"kind": "transition", "limit": 100})
    dissolve = next(item for item in transitions["items"] if item["id"] == "concat.cross-dissolve")
    speed = next(item for item in dissolve["params"] if item["key"] == "speed")
    assert speed["min"] == 0.25
    assert speed["max"] == 4
    assert speed["default"] == 1

    audio = service.invoke("effects_list", {"kind": "audio", "limit": 100})
    assert any(item["id"] == "concat.bass" for item in audio["items"])

    motion = service.invoke("effects_list", {"query": "concat.animation-motion-blur"})
    assert motion["total"] == 1
    motion_params = {item["key"]: item for item in motion["items"][0]["params"]}
    assert motion_params["strength"]["default"] == 50
    assert motion_params["motion_x"]["min"] == -2



def test_effects_list_schema_is_project_independent():
    from hyperfame.modules.headless_production.engine import _tool_schema

    schema = _tool_schema("effects_list")
    assert "path" not in schema["properties"]
    assert schema["required"] == []
    assert schema["properties"]["kind"]["enum"] == [
        "effect", "filter", "audio", "transition", "generator",
    ]


def test_native_template_list_and_instantiate_fills_every_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    bundle = tmp_path / "config" / "HyperFame" / "Templates" / "Starter"
    bundle.mkdir(parents=True)
    manifest = {
        "concat": "0.1.0",
        "version": 1,
        "name": "Upstream Starter",
        "video": {"width": 1280, "height": 720, "rateNum": 30, "rateDen": 1},
        "media": [{
            "id": "slot-video", "name": "Footage", "kind": "video",
            "placeholder": True,
        }],
        "tracks": [{"id": "V1", "name": "Video 1"}],
        "clips": [{
            "id": "clip-1", "trackId": "V1", "mediaId": "slot-video",
            "kind": "video", "start": 0, "duration": 5,
        }],
    }
    (bundle / "template.json").write_text(json.dumps(manifest), encoding="utf-8")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"test video bytes")
    service = HeadlessProductionService()

    listed = service.invoke("template_list", {})
    assert listed["total"] == 1
    assert listed["templates"][0]["name"] == "Upstream Starter"
    assert listed["templates"][0]["slots"][0]["mediaId"] == "slot-video"
    assert listed["templates"][0]["slots"][0]["seconds"] == 5

    result = service.invoke("template_instantiate", {
        "template": str(bundle), "location": str(tmp_path / "projects"),
        "name": "New Project",
        "fills": [{"mediaId": "slot-video", "file": str(source)}],
    })
    assert result["success"] is True
    assert result["renderStarted"] is False
    assert result["slotCount"] == 1
    root, project = load_project(result["path"])
    assert project["title"] == "New Project"
    assert project["settings"]["width"] == 1280
    assert len(project["timeline"]["clips"]) == 1
    assert project["assets"][0]["path"]
    assert Path(project["assets"][0]["path"]).is_file()
    assert project["metadata"]["template_instance"]["templateName"] == "Upstream Starter"


def test_template_instantiate_rejects_unfilled_slots_without_creating_project(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    bundle = tmp_path / "config" / "HyperFame" / "Templates" / "Needs Fill"
    bundle.mkdir(parents=True)
    (bundle / "template.json").write_text(json.dumps({
        "concat": "0.1.0", "version": 1, "name": "Needs Fill",
        "video": {"width": 1920, "height": 1080, "rateNum": 30, "rateDen": 1},
        "media": [{"id": "slot-a", "kind": "video", "placeholder": True}],
        "tracks": [{"id": "V1", "name": "Video"}],
        "clips": [{"id": "c1", "trackId": "V1", "mediaId": "slot-a",
                   "kind": "video", "start": 0, "duration": 2}],
    }), encoding="utf-8")
    service = HeadlessProductionService()
    destination = tmp_path / "projects" / "Incomplete"
    try:
        service.invoke("template_instantiate", {
            "template": str(bundle), "location": str(destination.parent),
            "name": destination.name, "fills": [],
        })
    except HeadlessProductionError as exc:
        assert "unfilled slot" in str(exc)
    else:
        raise AssertionError("unfilled template slots must be rejected")
    assert not destination.exists()


def test_template_tool_schemas_are_project_independent():
    from hyperfame.modules.headless_production.engine import _tool_schema

    listing = _tool_schema("template_list")
    assert listing["required"] == []
    assert "path" not in listing["properties"]

    instantiate = _tool_schema("template_instantiate")
    assert set(instantiate["required"]) == {"template", "location", "name", "fills"}
    assert "expectedRevision" not in instantiate["properties"]


def test_original_upstream_sfx_files_are_integrity_checked_and_prepared(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = make_project(tmp_path)
    service = HeadlessProductionService()

    catalogue = service.invoke("preset_catalogue", {
        "path": str(root), "family": "sfx", "limit": 100,
    })
    bundled = [row for row in catalogue["items"] if row["availability"] == "bundled"]
    missing = [row for row in catalogue["items"] if row["availability"] == "catalogued-source-audio-not-bundled"]
    assert len(bundled) == 50
    assert missing == []

    prepared = service.invoke("sfx_library", {
        "path": str(root), "mode": "prepare",
        "id": "sfx.pack-whoosh-01", "confirm": True,
    })
    audio = Path(prepared["path"])
    assert audio.is_file()
    assert prepared["origin"] == "Scene Builder bundled CC0 audio"
    assert prepared["sha256"] == "bb0223da38fc8408fb3b97f1435f778c2f2a4236d34d6e64da55fcf4c3c7907d"
    assert prepared["format"].startswith("WAV PCM ")

    restored_assets = {
        "sfx.pack-click-02": "168456b83521b81cc553c24bf05639b4d3ae4e44cd152c6e41e558177a7f6e0f",
        "sfx.pack-chime-01": "b8eddb36f81bfa14ca9c9bce51acd98cc4e3692fc6020eff377409373dbb4301",
    }
    for asset_id, expected_sha256 in restored_assets.items():
        restored = service.invoke("sfx_library", {
            "path": str(root), "mode": "prepare", "id": asset_id, "confirm": True,
        })
        assert Path(restored["path"]).is_file()
        assert restored["sha256"] == expected_sha256


def test_bulk_color_grade_mcp_apply_validate_and_reset(tmp_path):
    root = make_project(tmp_path)
    service = HeadlessProductionService()
    _, project = load_project(root)
    track_id = project["timeline"]["tracks"][0]["track_id"]
    revision = project_revision(project)
    add_ops = [{"action": "clip_add", "assetId": "asset-video-1",
                "trackId": track_id, "start": 0, "duration": 5}]
    add_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "operations": add_ops,
    })
    added = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": revision, "dryRun": False,
        "expectedCandidateRevision": add_dry["candidateRevision"], "operations": add_ops,
    })
    _, project = load_project(root)
    clip_id = project["timeline"]["clips"][0]["clip_id"]
    grade_ops = [{
        "action": "bulk_color_grade", "mode": "apply", "clipIds": [clip_id],
        "settings": {
            "temperature": 5600, "tint": 8, "saturation": 18,
            "exposure": 0.5, "brightness": 5, "contrast": 12,
            "highlights": -20, "shadows": 15, "whites": 4, "blacks": -5,
            "sharpen": 10, "fade": 2, "vignette": 15,
            "lift": 0.1, "gamma": -0.05, "gain": 0.08,
            "luma.0.x": 0, "luma.0.y": 0,
            "luma.1.x": 1, "luma.1.y": 1,
        },
    }]
    dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"],
        "operations": grade_ops,
    })
    assert dry["dryRun"] is True
    committed = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": added["revision"], "dryRun": False,
        "expectedCandidateRevision": dry["candidateRevision"], "operations": grade_ops,
    })
    _, graded = load_project(root)
    clip = graded["timeline"]["clips"][0]
    native_effects = clip["properties"]["concat_native_clip"]["videoEffects"]
    assert native_effects[0]["id"] == "concat.adjust"
    assert native_effects[0]["params"]["temperature"] == 5600
    assert native_effects[0]["params"]["luma.1.y"] == 1
    assert clip["properties"]["videoEffects"] == native_effects
    assert project_revision(graded) == committed["revision"]

    invalid_ops = [{
        "action": "bulk_color_grade", "mode": "apply", "clipIds": [clip_id],
        "settings": {"temperature": 12000},
    }]
    with pytest.raises(HeadlessProductionError, match="at most 11000"):
        service.invoke("batch_edit", {
            "path": str(root), "expectedRevision": committed["revision"],
            "operations": invalid_ops,
        })
    _, unchanged = load_project(root)
    assert project_revision(unchanged) == committed["revision"]

    reset_ops = [{"action": "bulk_color_grade", "mode": "reset", "clipIds": [clip_id]}]
    reset_dry = service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": committed["revision"],
        "operations": reset_ops,
    })
    service.invoke("batch_edit", {
        "path": str(root), "expectedRevision": committed["revision"], "dryRun": False,
        "expectedCandidateRevision": reset_dry["candidateRevision"], "operations": reset_ops,
    })
    _, reset_project = load_project(root)
    reset_clip = reset_project["timeline"]["clips"][0]
    assert reset_clip["properties"]["concat_native_clip"]["videoEffects"] == []
    assert reset_clip["properties"]["videoEffects"] == []
