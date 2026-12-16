"""Build and bundle the pinned original Scene Builder Concat MCP executable.

Run from any working directory:
    python scripts/build_concat_mcp.py

The Rust implementation remains in Source/Scene-Builder; this script only
builds its concat-mcp binary and copies it into Desktop/bin for packaging.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


def main() -> int:
    desktop = Path(__file__).resolve().parents[1]
    repository = desktop.parents[1]
    configured = os.environ.get("HYPERFAME_SCENE_BUILDER_UPSTREAM")
    source = Path(configured).expanduser() if configured else (
        repository / "Source" / "Scene-Builder" / "upstream" / "src"
    )
    if not (source / "Cargo.toml").is_file() or not (
        source / "crates" / "concat-mcp" / "Cargo.toml"
    ).is_file():
        raise SystemExit(f"Pinned Scene Builder Rust workspace not found: {source}")
    cargo = shutil.which("cargo")
    if not cargo:
        raise SystemExit("Rust Cargo is required to build the native Concat MCP executable.")
    env = os.environ.copy()
    env.setdefault("CARGO_BUILD_JOBS", "1")
    env.setdefault("CARGO_INCREMENTAL", "0")
    subprocess.run(
        [cargo, "build", "--locked", "--release", "-p", "concat-mcp", "--bin", "concat-mcp"],
        cwd=source,
        env=env,
        check=True,
    )
    executable = source / "target" / "release" / (
        "concat-mcp.exe" if os.name == "nt" else "concat-mcp"
    )
    if not executable.is_file():
        raise SystemExit(f"Cargo completed but the executable is missing: {executable}")
    destination = desktop / "bin" / executable.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(executable, destination)
    if os.name != "nt":
        destination.chmod(destination.stat().st_mode | 0o111)
    print(f"Bundled original Concat MCP: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
