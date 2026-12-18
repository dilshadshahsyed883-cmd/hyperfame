"""Install a pinned, sparse, source-backed creative asset library."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

from .catalog import (
    SOURCE_REPOSITORY, SOURCE_REVISION, build_asset_manifest,
    managed_source_root,
)

# Keep license notices and only the upstream catalogue directories/files used
# by the native creative-assets service. No unrelated application checkout.
SPARSE_PATHS = (
    "/LICENSE*", "/COPYING*", "/NOTICE*",
    "/upstream/src/crates/concat-api/src/sfx_catalogue.rs",
    "/upstream/src/crates/concat-api/src/sfx_assets/",
    "/upstream/src/crates/concat-text/fonts/",
    "/upstream/src/crates/concat/text-presets/",
    "/upstream/src/crates/concat-effects/src/cinematic_luts.rs",
    "/upstream/src/crates/concat-effects/cinematic-luts/",
    "/upstream/src/crates/concat-project/overlay-assets/",
    "/cloud_render/scenebuilder/hybrid/fonts.py",
    "/cloud_render/scenebuilder/hybrid/font_layout.py",
    "/cloud_render/scenebuilder/hybrid/looks_catalogue.json",
)


def _git(root: Path, *args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], input=input_text,
        encoding="utf-8", errors="replace", capture_output=True,
        timeout=600, check=True,
    )
    return result.stdout.strip()


def _validate(root: Path) -> dict:
    if _git(root, "rev-parse", "HEAD") != SOURCE_REVISION:
        raise ValueError("Creative asset revision does not match the pinned source.")
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Cached creative asset checkout contains local edits.")
    manifest = build_asset_manifest(root)
    if manifest.get("source_revision") != SOURCE_REVISION:
        raise ValueError("Creative asset manifest revision mismatch.")
    return manifest


def ensure_assets() -> dict:
    """Fetch once, validate the full inventory, and keep previous caches intact."""
    target = managed_source_root()
    if target is None:
        raise RuntimeError("LOCALAPPDATA is missing; cannot locate the managed asset library.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_dir():
        try:
            return _validate(target)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            # Preserve damaged/edited cache for recovery rather than resetting it.
            pass
    with tempfile.TemporaryDirectory(prefix="asset-stage-", dir=target.parent) as work:
        stage = Path(work) / "source"
        stage.mkdir()
        _git(stage, "init")
        _git(stage, "config", "core.longpaths", "true")
        _git(stage, "remote", "add", "origin", SOURCE_REPOSITORY + ".git")
        _git(stage, "config", "remote.origin.promisor", "true")
        _git(stage, "config", "remote.origin.partialclonefilter", "blob:none")
        _git(stage, "sparse-checkout", "set", "--no-cone", "--stdin",
             input_text="\n".join(SPARSE_PATHS) + "\n")
        _git(stage, "fetch", "--depth=1", "--filter=blob:none", "origin", SOURCE_REVISION)
        _git(stage, "checkout", "--detach", "FETCH_HEAD")
        manifest = _validate(stage)
        backup = None
        if target.exists():
            backup = target.parent / ("recovery-" + uuid.uuid4().hex)
            target.rename(backup)
        try:
            stage.rename(target)
        except OSError:
            if backup is not None and not target.exists():
                backup.rename(target)
            raise
        return manifest


def main() -> None:
    manifest = ensure_assets()
    print(json.dumps({"source_revision": manifest["source_revision"], "counts": manifest["counts"]}))


if __name__ == "__main__":
    main()
