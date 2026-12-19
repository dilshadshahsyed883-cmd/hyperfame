import os
import time
from pathlib import Path

import pytest

from hyperfame.core.cache import (cache_usage, project_cache_dir, project_cache_root,
                                  prune_preview_cache, temporary_project_dir)
from hyperfame.core.project import create_project, load_project
from hyperfame.core.media_library import scan_media_folder
from hyperfame.modules.ai_video_studio.engines.project_scanner import _candidate_images


def test_cache_scope_and_clear_protect_sources(tmp_path):
    root = tmp_path / "project"
    create_project(root, "Test")
    _, original = load_project(root)
    previews = project_cache_dir(root, "previews")
    thumb = previews / ("a" * 24 + ".png")
    thumb.write_bytes(b"preview")
    unknown = previews / "manual.png"
    unknown.write_bytes(b"manual")
    raw = project_cache_root(root) / "image-download-test"
    raw.mkdir()
    (raw / "source.png").write_bytes(b"source")
    (root / "media" / "source.png").write_bytes(b"media")
    (root / "thumbnails" / "old.png").write_bytes(b"legacy")
    authored = root / ".hyperfame" / "hyperframes"
    authored.mkdir(parents=True)
    (authored / "index.html").write_text("authored")
    with temporary_project_dir(root, "hyperframes") as active:
        running = Path(active) / "working.mp4"
        running.write_bytes(b"active")
        usage = cache_usage(root)
        assert usage["preview_count"] == 1 and usage["total_bytes"] > usage["preview_bytes"]
        assert prune_preview_cache(root, clear=True)["removed_count"] == 1
        assert not thumb.exists()
        assert unknown.exists() and running.exists() and (raw / "source.png").exists()
        assert (authored / "index.html").exists() and (root / "thumbnails" / "old.png").exists()
        assert (root / "media" / "source.png").exists()
        assert load_project(root)[1] == original
    assert not Path(active).exists()


def test_retention_and_size_policy(tmp_path):
    previews = project_cache_dir(tmp_path, "previews")
    now = time.time()
    for name, age in (("a", 50 * 86400), ("b", 100), ("c", 0)):
        path = previews / (name * 24 + ".png")
        path.write_bytes(b"x" * 10)
        os.utime(path, (now - age, now - age))
    assert prune_preview_cache(tmp_path, now=now, max_bytes=10)["removed_count"] == 2
    assert [p.name for p in previews.iterdir()] == ["c" * 24 + ".png"]


def test_cache_rejects_links_and_unknown_namespaces(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / ("a" * 24 + ".png")
    victim.write_bytes(b"keep")
    root = tmp_path / "project"
    root.mkdir()
    try:
        (root / "cache").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(ValueError):
        project_cache_dir(root, "previews")
    with pytest.raises(ValueError):
        prune_preview_cache(root, clear=True)
    assert victim.exists()
    with pytest.raises(ValueError):
        project_cache_dir(root, "../outside")


def test_cache_excluded_from_both_inventories(tmp_path):
    previews = project_cache_dir(tmp_path, "previews")
    (previews / ("a" * 24 + ".png")).write_bytes(b"preview")
    (tmp_path / "real.png").write_bytes(b"source")
    cache = project_cache_root(tmp_path)
    (cache / "download.png").write_bytes(b"download")
    assert [p.relative_path for p in scan_media_folder(tmp_path, probe_metadata=False)] == ["real.png"]
    assert _candidate_images(tmp_path, tmp_path / "Scanned_Images") == [tmp_path / "real.png"]


def test_scratch_removes_on_exception(tmp_path):
    with pytest.raises(RuntimeError):
        with temporary_project_dir(tmp_path, "render-legacy") as job:
            (Path(job) / "partial.mp4").write_bytes(b"partial")
            raise RuntimeError("cancel")
    assert not Path(job).exists()
