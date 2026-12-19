"""Persistent project-local queue; one immutable options snapshot per source."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
import json
import tempfile
from uuid import uuid4

from .engine import DownloadOptions, normalize_youtube_url, validate_options

MODE_LABELS = {"video": "Full Video", "video_only": "Video Only", "audio": "Audio Only"}
TERMINAL = {"completed", "failed", "cancelled"}


@dataclass
class QueueItem:
    url: str
    options: DownloadOptions
    id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "pending"
    detail: str = ""


class DownloadQueue:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / ".youtube-queue.json"
        self.items: list[QueueItem] = []

    def _options(self, raw):
        options = DownloadOptions(**raw)
        options.output_dir = str(self.root)
        options.ffmpeg_location = ""
        if options.download_archive:
            options.download_archive = str(self.root / ".youtube-download-archive.txt")
        return validate_options(options)

    def load(self):
        self.items = []
        if self.path.is_symlink():
            raise ValueError("Unsafe queue state path")
        if not self.path.exists():
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Invalid download queue.")
        rows = raw.get("items")
        if rows is None:
            # Migrate the old single-options queue without losing history.
            rows = []
            pending = list(raw.get("pending", []))
            for result in raw.get("results", []):
                if isinstance(result, dict) and result.get("url"):
                    rows.append({"url": result["url"], "options": raw["options"],
                                 "status": result.get("status", "failed"), "detail": result.get("error", "")})
                    if result["url"] in pending:
                        pending.remove(result["url"])
            rows.extend({"url": url, "options": raw["options"], "status": "pending"} for url in pending)
        if not isinstance(rows, list):
            raise ValueError("Invalid download queue items.")
        loaded = []
        ids = set()
        for row in rows:
            options = self._options(row["options"])
            url = normalize_youtube_url(row["url"], options.playlist)
            status = row.get("status", "pending")
            if status not in TERMINAL:
                status = "pending"  # interrupted work is recoverable, not auto-started
            identifier = str(row.get("id") or uuid4().hex)
            if identifier in ids:
                identifier = uuid4().hex
            ids.add(identifier)
            loaded.append(QueueItem(url, options, identifier, status, str(row.get("detail") or "")))
        self.items = loaded

    def save(self):
        if self.path.is_symlink():
            raise ValueError("Unsafe queue state path")
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root,
                     prefix=".youtube-queue-", suffix=".tmp", delete=False) as stream:
                temp = Path(stream.name)
                json.dump({"version": 2, "items": [asdict(item) for item in self.items]}, stream, indent=2)
            temp.replace(self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def append(self, urls, options):
        options = self._options(asdict(options))
        validated = [normalize_youtube_url(url, options.playlist) for url in urls]
        existing = {(item.url, json.dumps(asdict(item.options), sort_keys=True))
                    for item in self.items if item.status in {"pending", "running"}}
        added = []
        for url in validated:
            signature = (url, json.dumps(asdict(options), sort_keys=True))
            if signature in existing:
                continue
            existing.add(signature)
            item = QueueItem(url, self._options(asdict(options)))
            self.items.append(item)
            added.append(item)
        return added

    def retry(self, ids):
        count = 0
        for item in self.items:
            if item.id in ids and item.status in {"failed", "cancelled"}:
                item.status, item.detail = "pending", ""
                count += 1
        return count

    def clear_completed(self):
        self.items = [item for item in self.items if item.status != "completed"]

    def next(self):
        return next((item for item in self.items if item.status == "pending"), None)
