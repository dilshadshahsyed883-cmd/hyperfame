"""Cancellable, non-destructive project inventory shared by GUI and headless jobs."""
from __future__ import annotations
import hashlib
from pathlib import Path
from collections import defaultdict
import os

from .media_library import scan_media_folder, referenced_media_paths
from .image_similarity import fingerprint, SimilarityIndex


def file_hash(path, cancel_event=None):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Media scan cancelled.")
            digest.update(chunk)
    return digest.hexdigest()


def inventory_report(root, document, *, cache=None, cancel_event=None, progress=None, perceptual=True):
    root = Path(root).resolve()
    cache = cache if cache is not None else {}
    emit = progress or (lambda _event: None)
    assets = scan_media_folder(root, probe_metadata=True, cancel_event=cancel_event,
                               progress=lambda n: emit({"stage": "scan", "done": n}))
    references = referenced_media_paths(document, root)
    normalized = {os.path.normcase(str(p)) for p in references}
    hashes = defaultdict(list)
    index = SimilarityIndex()
    rows = []
    for n, asset in enumerate(assets):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Media scan cancelled.")
        path = Path(asset.path)
        row = asset.to_dict()
        row.update(status="Referenced" if os.path.normcase(str(path.resolve())) in normalized else "Not referenced",
                   sha256="", duplicate=False, near_duplicates=[])
        try:
            stat = path.stat()
            key = (str(path), stat.st_size, stat.st_mtime_ns)
            digest = cache.get(key) or file_hash(path, cancel_event)
            cache[key] = digest
            row["sha256"] = digest
            hashes[digest].append(n)
            if perceptual and asset.media_type == "image" and asset.probe_status == "ok":
                signature = fingerprint(path)
                for match in index.matches(signature):
                    # Exact duplicates already have their own report flag.
                    if rows[match]["sha256"] != digest:
                        row["near_duplicates"].append(rows[match]["relative_path"])
                        if len(rows[match]["near_duplicates"]) < 20:
                            rows[match]["near_duplicates"].append(row["relative_path"])
                index.add(n, signature)
        except InterruptedError:
            raise
        except (OSError, ValueError):
            pass
        rows.append(row)
        emit({"stage": "hash", "done": n+1, "total": len(assets)})
    for ids in hashes.values():
        if len(ids) > 1:
            for n in ids:
                rows[n]["duplicate"] = True
    return {"folder": str(root), "rows": rows, "total_bytes": sum(r["size_bytes"] for r in rows),
            "missing_paths": sorted(str(p) for p in references if not p.is_file())}
