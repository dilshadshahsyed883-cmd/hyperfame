"""Shared in-session render job records for all HyperFame export engines."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from hyperfame.core.diagnostic_logs import event as diagnostic_event
from PySide6.QtCore import QObject, Signal


JOB_STATUSES = frozenset({
    "queued", "running", "cancelling", "completed", "cancelled", "failed", "unknown",
})


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class RenderJob:
    job_id: str
    engine: str
    operation: str
    project_root: str
    status: str = "queued"
    progress: float | None = None
    message: str = "Queued"
    output_path: str = ""
    error: str = ""
    external_id: str = ""
    fps: float | None = None
    speed: str = ""
    frame: int | None = None
    elapsed_seconds: float | None = None
    remaining_seconds: float | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RenderJobStore(QObject):
    """One status registry shared by the FFmpeg, HyperFrames and GPU adapters."""

    jobsChanged = Signal()

    def __init__(self, parent: QObject | None = None, settings=None, history_key="render_jobs.history") -> None:
        super().__init__(parent)
        self.settings = settings
        self.history_key = history_key
        self._jobs: dict[str, RenderJob] = {}
        self._load_history()

    def _load_history(self) -> None:
        if self.settings is None:
            return
        rows = self.settings.get(self.history_key, []) or []
        if not isinstance(rows, list):
            return
        for row in rows[-100:]:
            if not isinstance(row, dict) or not all(
                row.get(key) for key in ("job_id", "engine", "operation")
            ):
                continue
            try:
                job = RenderJob(
                    job_id=str(row["job_id"]),
                    engine=str(row["engine"]),
                    operation=str(row["operation"]),
                    project_root=str(row.get("project_root", "")),
                    status=str(row.get("status", "unknown")),
                    progress=row.get("progress"),
                    message=str(row.get("message", "")),
                    output_path=str(row.get("output_path", "")),
                    error=str(row.get("error", "")),
                    external_id=str(row.get("external_id", "")),
                    fps=row.get("fps"),
                    speed=str(row.get("speed", "")),
                    frame=row.get("frame"),
                    elapsed_seconds=row.get("elapsed_seconds"),
                    remaining_seconds=row.get("remaining_seconds"),
                    created_at=str(row.get("created_at", "")),
                    updated_at=str(row.get("updated_at", "")),
                )
            except (TypeError, ValueError):
                continue
            if not job.job_id or job.status not in JOB_STATUSES:
                continue
            if job.status in {"queued", "running", "cancelling"}:
                job.status = "unknown"
                job.updated_at = _timestamp()
            if job.status == "unknown":
                job.message = "Previous session ended; output unverified."
            self._jobs[job.job_id] = job

    def _persist_history(self) -> None:
        if self.settings is not None:
            self.settings.set(self.history_key, [job.to_dict() for job in self.all()[:100]])
    def create(
        self,
        engine: str,
        operation: str,
        project_root: str,
        *,
        job_id: str | None = None,
        external_id: str = "",
        status: str = "queued",
        message: str = "Queued",
    ) -> str:
        if status not in JOB_STATUSES:
            raise ValueError(f"Unsupported render job status: {status}")
        identifier = job_id or uuid4().hex
        now = _timestamp()
        existing = self._jobs.get(identifier)
        if existing is not None:
            self.update(identifier, status=status, message=message, external_id=external_id or existing.external_id)
            return identifier
        self._jobs[identifier] = RenderJob(
            job_id=identifier,
            engine=str(engine),
            operation=str(operation),
            project_root=str(project_root),
            status=status,
            message=str(message),
            external_id=str(external_id),
            created_at=now,
            updated_at=now,
        )
        self._persist_history()
        diagnostic_event(engine, "%s [%s]: %s", operation, identifier[:8], status)
        self.jobsChanged.emit()
        return identifier

    def update(self, job_id: str, **changes: Any) -> RenderJob:
        job = self._jobs.get(str(job_id))
        if job is None:
            raise KeyError(f"Unknown render job: {job_id}")
        allowed = {
            "status", "progress", "message", "output_path", "error", "external_id",
            "fps", "speed", "frame", "elapsed_seconds", "remaining_seconds",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unsupported render job fields: {', '.join(sorted(unknown))}")
        if "status" in changes and changes["status"] not in JOB_STATUSES:
            raise ValueError(f"Unsupported render job status: {changes['status']}")
        if "progress" in changes and changes["progress"] is not None:
            value = float(changes["progress"])
            if value < 0 or value > 100:
                raise ValueError("Render job progress must be between 0 and 100.")
            changes["progress"] = value
        for key in ("fps", "elapsed_seconds", "remaining_seconds"):
            if key in changes and changes[key] is not None:
                changes[key] = max(0.0, float(changes[key]))
        if "frame" in changes and changes["frame"] is not None:
            changes["frame"] = max(0, int(changes["frame"]))
        if "speed" in changes:
            changes["speed"] = str(changes["speed"] or "")
        old_status, old_progress, old_message, old_error = job.status, job.progress, job.message, job.error
        for key, value in changes.items():
            setattr(job, key, value)
        job.updated_at = _timestamp()
        self._persist_history()
        bucket = lambda value: None if value is None else int(value // 5)
        if (job.status != old_status or bucket(job.progress) != bucket(old_progress)
                or job.error != old_error or job.message != old_message):
            percent = "" if job.progress is None else f" · {job.progress:.1f}%"
            diagnostic_event(job.engine, "%s [%s]: %s%s · %s%s", job.operation, job.job_id[:8],
                             job.status, percent, job.message, f" · {job.error}" if job.error else "",
                             level=40 if job.status == "failed" else 30 if job.status in {"cancelled", "unknown"} else 20)
        self.jobsChanged.emit()
        return job

    def get(self, job_id: str) -> RenderJob | None:
        return self._jobs.get(str(job_id))

    def all(self) -> list[RenderJob]:
        return sorted(self._jobs.values(), key=lambda item: item.created_at, reverse=True)

    def clear_finished(self) -> int:
        # Clear historical records only, never output files or live jobs.
        finished = {"completed", "failed", "cancelled", "unknown"}
        removed = [key for key, job in self._jobs.items() if job.status in finished]
        for key in removed:
            self._jobs.pop(key, None)
        if removed:
            self._persist_history()
            self.jobsChanged.emit()
        return len(removed)

    def to_dicts(self) -> list[dict[str, Any]]:
        return [job.to_dict() for job in self.all()]
