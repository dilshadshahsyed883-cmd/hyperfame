"""Use the pinned original Concat ZIP packager; never implement a new ZIP schema."""
from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .adapter import build_concat_manifest


def _original_source_root() -> Path:
    repository_root = Path(__file__).resolve().parents[6]
    source_root = repository_root / "Source" / "Scene-Builder"
    if not (source_root / "cloud_render" / "scenebuilder" / "project_bundle.py").is_file():
        raise RuntimeError(
            "Original Scene Builder source submodule is missing. Run: "
            "git submodule update --init Source/Scene-Builder"
        )
    value = str(source_root)
    if value not in sys.path:
        sys.path.insert(0, value)
    return source_root


def _original_packager():
    _original_source_root()
    from cloud_render.scenebuilder.project_bundle import pack, restore
    return pack, restore


def read_bundle_manifest(bundle_path: str | Path) -> dict[str, Any]:
    """Read the project JSON from an already-created original-format bundle."""
    path = Path(bundle_path).expanduser().resolve(strict=True)
    with zipfile.ZipFile(path, "r") as archive:
        control = json.loads(archive.read("bundle.json"))
        if not isinstance(control, dict) or control.get("version") != 1:
            raise ValueError("Unsupported original Concat bundle control manifest.")
        project_name = control.get("project_file")
        if project_name not in {"concat.json", "wolfcut.json"}:
            raise ValueError("Bundle does not name a supported Concat project file.")
        return json.loads(archive.read("project/" + project_name).decode("utf-8-sig"))


def prepare_project_bundle(
    project_root: str | Path,
    project: dict[str, Any],
    destination: str | Path,
) -> dict[str, Any]:
    """Convert, package and round-trip-verify using the original pack/restore code."""
    root = Path(project_root).expanduser().resolve(strict=True)
    output = Path(destination).expanduser().absolute()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing GPU bundle: {output}")
    manifest = build_concat_manifest(root, project)
    pack, restore = _original_packager()
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="hyperfame-gpu-project-") as temporary:
        source = Path(temporary) / "source"
        source.mkdir()
        (source / "concat.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        try:
            packed = pack(source, output)
            restored = Path(temporary) / "restored"
            restore(output, restored)
            restored_manifest = json.loads(
                (restored / "concat.json").read_text(encoding="utf-8")
            )
            if (len(restored_manifest.get("clips", [])) != len(manifest["clips"])
                    or len(restored_manifest.get("media", [])) != len(manifest["media"])):
                raise ValueError("Original packager round-trip changed the project references.")
            with zipfile.ZipFile(output, "r") as archive:
                control = json.loads(archive.read("bundle.json"))
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    return {
        "path": str(output),
        "files": int(packed.get("files", 0)),
        "references": int(packed.get("references", 0)),
        "bytes": int(packed.get("bytes", 0)),
        "bundle_bytes": output.stat().st_size,
        "bundle_version": control.get("version"),
        "project_file": control.get("project_file"),
        "render_contract": control.get("render_contract"),
        "render_mode": "cuda-hybrid-v1",
        "round_trip_verified": True,
    }
