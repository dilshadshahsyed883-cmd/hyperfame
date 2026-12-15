"""Shared in-session render job records for all HyperFame export engines."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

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
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RenderJobStore(QObject):
    """One status registry shared by the FFmpeg, HyperFrames and GPU adapters."""

    jobsChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs: dict[str, RenderJob] = {}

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
        self.jobsChanged.emit()
        return identifier

    def update(self, job_id: str, **changes: Any) -> RenderJob:
        job = self._jobs.get(str(job_id))
        if job is None:
            raise KeyError(f"Unknown render job: {job_id}")
        allowed = {"status", "progress", "message", "output_path", "error", "external_id"}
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
        for key, value in changes.items():
            setattr(job, key, value)
        job.updated_at = _timestamp()
        self.jobsChanged.emit()
        return job

    def get(self, job_id: str) -> RenderJob | None:
        return self._jobs.get(str(job_id))

    def all(self) -> list[RenderJob]:
        return sorted(self._jobs.values(), key=lambda item: item.created_at, reverse=True)

    def to_dicts(self) -> list[dict[str, Any]]:
        return [job.to_dict() for job in self.all()]
