"""Use the pinned original Concat ZIP packager; never implement a new ZIP schema."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .adapter import build_concat_manifest


_SUBMODULE_PATH = Path("Source") / "Scene-Builder"
_REQUIRED_PACKAGER_FILES = (
    Path("cloud_render/scenebuilder/project_bundle.py"),
    Path("cloud_render/scenebuilder/hybrid/contract.py"),
    Path("cloud_render/scenebuilder/hybrid/transition_sfx.py"),
)


def _repository_root() -> Path:
    """Find the HyperFame checkout even when the package is installed below it."""
    module_path = Path(__file__).resolve()
    for parent in module_path.parents:
        if (parent / ".gitmodules").is_file():
            return parent
    # Preserve support for source layouts that do not carry Git metadata.
    return module_path.parents[6]


def _source_is_ready(source_root: Path) -> bool:
    return all((source_root / relative).is_file() for relative in _REQUIRED_PACKAGER_FILES)


def _original_source_root() -> Path:
    """Resolve the pinned Scene Builder source, initializing its submodule on demand.

    GPU ZIP preparation is the only feature that needs this optional source.
    The first export initializes the exact gitlink recorded by HyperFame's main
    checkout, so users do not need to run a Git command manually.
    """
    repository_root = _repository_root()
    source_root = repository_root / _SUBMODULE_PATH
    if not _source_is_ready(source_root):
        git_metadata = repository_root / ".git"
        gitmodules = repository_root / ".gitmodules"
        if not git_metadata.exists() or not gitmodules.is_file():
            raise RuntimeError(
                "The original Scene Builder packager is not installed, and this "
                "HyperFame installation has no Git checkout metadata to initialize it. "
                "Update or reinstall HyperFame from its Git checkout, then retry GPU ZIP preparation."
            )

        git_executable = shutil.which("git")
        if not git_executable:
            raise RuntimeError(
                "GPU ZIP preparation needs the original Scene Builder source, but Git "
                "is not installed or is not available on PATH. Install Git and retry; "
                "HyperFame will initialize the source automatically."
            )

        command = [
            git_executable,
            "submodule",
            "update",
            "--init",
            "--",
            _SUBMODULE_PATH.as_posix(),
        ]
        environment = os.environ.copy()
        environment["GIT_TERMINAL_PROMPT"] = "0"
        environment["GCM_INTERACTIVE"] = "never"
        try:
            result = subprocess.run(
                command,
                cwd=str(repository_root),
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                env=environment,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "Timed out while automatically downloading the original Scene Builder "
                "source. Check the internet connection and retry GPU ZIP preparation."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Could not start Git to initialize the Scene Builder source: {exc}"
            ) from exc

        if result.returncode != 0 or not _source_is_ready(source_root):
            detail = (result.stderr or result.stdout or "").strip()
            if not detail:
                detail = f"Git exited with code {result.returncode}."
            raise RuntimeError(
                "HyperFame could not automatically initialize its original Scene Builder "
                f"source dependency. Check the internet connection and Git access, then retry. {detail[:1200]}"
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

    # Resolve/initialize the optional upstream dependency before doing export work.
    pack, restore = _original_packager()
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
