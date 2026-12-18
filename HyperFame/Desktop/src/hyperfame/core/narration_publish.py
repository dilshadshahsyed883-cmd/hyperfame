"""Rollback-safe publication of generated narration files."""
from pathlib import Path
import os

def publish_narration(project: Path, staged: Path) -> None:
    """Publish generated files as a rollback-safe set; never touch unrelated files."""
    managed = ("Narration/Sections/section_*.mp3", "Narration/narration.mp3",
               "Narration/narration_sections.json", "Narration/narration_manifest.json",
               "Analysis/Sections/section_*.json", "Analysis/transcript.json",
               "Analysis/transcript.txt")
    old = {p.relative_to(project) for pattern in managed for p in project.glob(pattern) if p.is_file()}
    new = {p.relative_to(staged) for pattern in managed for p in staged.glob(pattern) if p.is_file()}
    for name in old | new:
        dest = project / name
        if dest.is_symlink() or not dest.resolve().is_relative_to(project):
            raise ValueError(f"Unsafe narration output path: {name}")
    backup = staged.parent / "backup"
    moved, installed = [], []
    try:
        for name in sorted(old):
            target = backup / name
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(project / name, target)
            moved.append(name)
        for name in sorted(new):
            dest = project / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged / name, dest)
            installed.append(name)
    except BaseException:
        for name in reversed(installed):
            (project / name).unlink(missing_ok=True)
        for name in reversed(moved):
            os.replace(backup / name, project / name)
        raise


