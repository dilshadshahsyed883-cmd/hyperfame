import json
from pathlib import Path

import pytest

from hyperfame.core.project import create_project
from hyperfame.integrations.hyperframes.json_cli import import_blueprint, read_blueprint
from hyperfame.integrations.hyperframes.project_sync import WORKSPACE_DIRECTORY
from hyperfame.integrations.hyperframes.segments import discover_segments, prepare_segment


def blueprint(tmp_path, **updates):
    request = {
        "compositionId": "intro",
        "html": '<template><div id="root" data-composition-id="intro"><div id="text" class="clip" data-start="0" data-duration="3" data-track-index="0">INTRO</div></div></template>',
        "start": 7,
        "duration": 3,
    }
    request.update(updates)
    file = tmp_path / "intro.json"
    file.write_text(json.dumps(request), encoding="utf-8")
    return file


def test_import_json_reuses_segment_pipeline(tmp_path):
    doc = create_project(tmp_path, "CLI test")
    file = blueprint(tmp_path)
    result = import_blueprint(tmp_path, doc, file)
    assert result["success"]
    segment, = discover_segments(tmp_path, doc)
    assert (segment.composition_id, segment.start, segment.duration) == ("intro", 7, 3)
    workspace = tmp_path / WORKSPACE_DIRECTORY
    before = (workspace / "index.html").read_bytes()
    with pytest.raises(FileExistsError):
        import_blueprint(tmp_path, doc, file)
    assert (workspace / "index.html").read_bytes() == before
    prepare_segment(tmp_path, doc, segment, tmp_path / "snapshot")
    assert (tmp_path / "snapshot/compositions/intro.html").exists()
    assert not doc["timeline"]["clips"]


@pytest.mark.parametrize("updates", [
    {"start": -1}, {"duration": 0}, {"start": float("nan")},
    {"duration": True}, {"compositionId": "../unsafe"},
    {"html": "<template>wrong root</template>"}, {"command": "render"},
])
def test_invalid_blueprints_rejected(tmp_path, updates):
    with pytest.raises(ValueError):
        read_blueprint(blueprint(tmp_path, **updates))


def test_untrusted_cli_requires_explicit_flag(tmp_path):
    from hyperfame.integrations.hyperframes.json_cli import main
    with pytest.raises(SystemExit) as exc:
        main(["--project", str(tmp_path), "--json", str(blueprint(tmp_path))])
    assert exc.value.code == 2


def test_batch_json_imports_multiple_and_skips_duplicates(tmp_path):
    from hyperfame.integrations.hyperframes.json_cli import read_batch, import_batch
    doc = create_project(tmp_path, "Batch")
    first = json.loads(blueprint(tmp_path).read_text())
    second = dict(first, compositionId="outro", start=15,
                  html=first["html"].replace("intro", "outro"))
    invalid = dict(first, duration=-1)
    bundle = tmp_path / "batch.json"
    bundle.write_text(json.dumps({"segments": [first, second, invalid]}))
    single = blueprint(tmp_path)
    requests, errors = read_batch([bundle, single])
    assert len(requests) == 3 and len(errors) == 1
    result = import_batch(tmp_path, doc, requests, failures=errors)
    assert len(result["imported"]) == 2
    assert len(result["skipped"]) == 1
    assert len(result["failed"]) == 1
    assert [(seg.composition_id, seg.start) for seg in discover_segments(tmp_path, doc)] == [
        ("intro", 7), ("outro", 15)
    ]


def test_array_and_missing_file_are_handled_independently(tmp_path):
    from hyperfame.integrations.hyperframes.json_cli import read_batch
    first = json.loads(blueprint(tmp_path).read_text())
    bundle = tmp_path / "array.json"
    bundle.write_text(json.dumps([first]))
    requests, failures = read_batch([tmp_path / "missing.json", bundle])
    assert len(requests) == len(failures) == 1
