"""Prepare GPU ZIPs using HyperFame's native, worker-compatible packager."""
from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .adapter import build_concat_manifest
from .packager import BundleError, pack, restore


def read_bundle_manifest(bundle_path: str | Path) -> dict[str, Any]:
    """Read the project JSON from an already-created version-1 worker bundle."""
    path = Path(bundle_path).expanduser().resolve(strict=True)
    with zipfile.ZipFile(path, "r") as archive:
        try:
            control = json.loads(archive.read("bundle.json"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError(f"Invalid GPU bundle control manifest: {exc}") from exc
        if not isinstance(control, dict) or control.get("version") != 1:
            raise BundleError("Unsupported GPU bundle control manifest.")
        project_name = control.get("project_file")
        if project_name not in {"concat.json", "wolfcut.json"}:
            raise BundleError("Bundle does not name a supported Concat project file.")
        try:
            document = json.loads(
                archive.read("project/" + project_name).decode("utf-8-sig")
            )
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError(f"Invalid bundled Concat project: {exc}") from exc
        if not isinstance(document, dict):
            raise BundleError("Bundled Concat project must be a JSON object.")
        return document


def prepare_project_bundle(
    project_root: str | Path,
    project: dict[str, Any],
    destination: str | Path,
) -> dict[str, Any]:
    """Convert, package and round-trip-verify without external source dependencies."""
    root = Path(project_root).expanduser().resolve(strict=True)
    output = Path(destination).expanduser().absolute()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing GPU bundle: {output}")

    manifest = build_concat_manifest(root, project)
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
            if (
                len(restored_manifest.get("clips", [])) != len(manifest.get("clips", []))
                or len(restored_manifest.get("media", [])) != len(manifest.get("media", []))
            ):
                raise BundleError(
                    "Native GPU packager round-trip changed project clip or media references."
                )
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
