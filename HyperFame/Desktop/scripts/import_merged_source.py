"""Import the supplied merged AI Video Studio + PowerShell MCP source ZIP.

This is a source-import utility, not a test or build script. It copies only
Python source and the MCP capability manifest, applies package-relative import
rewrites, and leaves unrelated HyperFame modules untouched.
"""

from __future__ import annotations

import argparse
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DESTINATION = (
    REPOSITORY_ROOT / "src" / "hyperfame" / "modules" / "ai_video_studio"
)
SOURCE_PREFIX = "AI_Video_Studio/Core/"
ALLOWED_TOP_LEVEL = {"main.py", "services", "engines", "powershell_mcp"}


def _safe_relative_member(name: str) -> Path | None:
    member = PurePosixPath(name)
    if member.is_absolute() or ".." in member.parts or not member.parts:
        return None
    if not name.startswith(SOURCE_PREFIX):
        return None
    relative_parts = member.parts[2:]
    if not relative_parts or relative_parts[0] not in ALLOWED_TOP_LEVEL:
        return None
    relative = Path(*relative_parts)
    if "__pycache__" in relative.parts or "tests" in relative.parts:
        return None
    if relative.suffix not in {".py", ".json"}:
        return None
    return relative


def _rewrite_imports(relative: Path, content: str) -> str:
    if relative.name == "main.py":
        content = re.sub(r"(?m)^from services\.", "from .services.", content)
        content = re.sub(r"(?m)^from engines\.", "from .engines.", content)
    elif relative.parts[:1] == ("services",):
        content = re.sub(r"(?m)^from engines\.", "from ..engines.", content)
        content = re.sub(r"(?m)^from services\.", "from .", content)
    elif relative.parts[:1] == ("engines",):
        content = re.sub(r"(?m)^from services\.", "from ..services.", content)
    return content


def import_archive(
    archive: Path,
    destination: Path = DEFAULT_DESTINATION,
    *,
    overwrite: bool = False,
) -> list[Path]:
    archive = archive.expanduser().resolve()
    if not archive.is_file():
        raise FileNotFoundError(f"Source archive not found: {archive}")
    destination = destination.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="hyperfame-import-") as temporary:
        temp_root = Path(temporary)
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                relative = _safe_relative_member(info.filename)
                if relative is None or info.is_dir():
                    continue
                target = destination / relative
                if target.exists() and not overwrite:
                    raise FileExistsError(
                        f"Refusing to overwrite existing source file: {target}. "
                        "Use --overwrite only after reviewing the existing file."
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                payload = bundle.read(info)
                if relative.suffix == ".py":
                    text = payload.decode("utf-8-sig")
                    payload = _rewrite_imports(relative, text).encode("utf-8")
                staged = temp_root / relative
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(payload)
                shutil.copy2(staged, target)
                written.append(target)

    for package in (
        destination,
        destination / "services",
        destination / "engines",
        destination / "engines" / "nfl_clip_extractor",
        destination / "powershell_mcp",
    ):
        package.mkdir(parents=True, exist_ok=True)
        init_file = package / "__init__.py"
        if not init_file.exists():
            init_file.write_text('"""Imported HyperFame feature package."""\n', encoding="utf-8")

    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--destination", type=Path, default=DEFAULT_DESTINATION)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    written = import_archive(args.archive, args.destination, overwrite=args.overwrite)
    print(f"Imported {len(written)} source files into {args.destination}")
    print("No tests or application builds were run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
