"""Process-local asynchronous job tracking shared by headless engine tools."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
import subprocess
import threading
import uuid
from typing import Any, Callable


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class Job:
    job_id: str
    name: str
    state: str = "queued"
    created_at: str = field(default_factory=_now)
    started_at: str | None = None
    finished_at: str | None = None
    progress: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    error: str | None = None
    stdout: str = ""
    stderr: str = ""
    process: subprocess.Popen | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class JobManager:
    """Owns only jobs started by this MCP process; never adopts unrelated processes."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()

    def _insert(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.job_id] = job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(str(job_id))

    @staticmethod
    def _snapshot(job: Job) -> dict[str, Any]:
        with job.lock:
            return {
                "jobId": job.job_id,
                "name": job.name,
                "state": job.state,
                "createdAt": job.created_at,
                "startedAt": job.started_at,
                "finishedAt": job.finished_at,
                "progress": dict(job.progress),
                "result": job.result,
                "error": job.error,
                "stdout": job.stdout[-12000:],
                "stderr": job.stderr[-12000:],
                "returnCode": job.process.returncode if job.process else None,
                "cancellationRequested": job.cancel_event.is_set(),
            }

    def status(self, job_id: str) -> dict[str, Any]:
        job = self.get(job_id)
        if job is None:
            return {"success": False, "error": f"Unknown process-local job: {job_id}"}
        return self._snapshot(job)

    def start_callable(
        self,
        name: str,
        work: Callable[[threading.Event, Callable[..., None]], Any],
        *,
        verify: Callable[[Any], bool] | None = None,
    ) -> dict[str, Any]:
        job = Job(job_id=uuid.uuid4().hex, name=name)
        self._insert(job)

        def progress(**values: Any) -> None:
            with job.lock:
                job.progress.update(values)

        def run() -> None:
            with job.lock:
                job.state = "running"
                job.started_at = _now()
            try:
                result = work(job.cancel_event, progress)
                if job.cancel_event.is_set():
                    with job.lock:
                        job.state = "cancelled"
                        job.result = result
                elif verify is not None and not verify(result):
                    with job.lock:
                        job.state = "failed"
                        job.error = "The job returned but its output could not be verified."
                        job.result = result
                else:
                    with job.lock:
                        job.state = "completed"
                        job.result = result
            except (InterruptedError, KeyboardInterrupt) as exc:
                with job.lock:
                    job.state = "cancelled"
                    job.error = str(exc) or None
            except Exception as exc:
                with job.lock:
                    job.state = "failed"
                    job.error = str(exc)
            finally:
                with job.lock:
                    job.finished_at = _now()

        job.thread = threading.Thread(target=run, name=f"hyperfame-{name}", daemon=True)
        job.thread.start()
        return {"success": True, "jobId": job.job_id, "state": "running"}

    def start_process(
        self,
        name: str,
        command: list[str],
        *,
        cwd: str,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        verify: Callable[[int, str, str], bool] | None = None,
        progress: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            **kwargs,
        )
        job = Job(job_id=uuid.uuid4().hex, name=name, state="running", started_at=_now(), process=process)
        if progress:
            job.progress.update(progress)
        self._insert(job)

        def monitor() -> None:
            def drain(stream, field: str) -> None:
                if stream is None:
                    return
                for line in iter(stream.readline, ""):
                    with job.lock:
                        current = getattr(job, field)
                        setattr(job, field, (current + line)[-12000:])
                        if field == "stdout":
                            job.progress["lastOutputLine"] = line.rstrip()[-1000:]
                            import re
                            percent = re.search(r"(\\d{1,3})%", line)
                            if percent:
                                job.progress["percent"] = min(100, int(percent.group(1)))
                            frames = re.search(r"(?:frame|frames)\\s+(\\d+)\\s*/\\s*(\\d+)", line, re.I)
                            if frames:
                                job.progress["framesDone"] = int(frames.group(1))
                                job.progress["framesTotal"] = int(frames.group(2))

            readers = [
                threading.Thread(target=drain, args=(process.stdout, "stdout"), daemon=True),
                threading.Thread(target=drain, args=(process.stderr, "stderr"), daemon=True),
            ]
            for reader in readers:
                reader.start()
            try:
                process.wait(timeout=timeout)
                for reader in readers:
                    reader.join(timeout=2)
                if job.cancel_event.is_set():
                    with job.lock:
                        job.state = "cancelled"
                elif process.returncode != 0:
                    with job.lock:
                        job.state = "failed"
                        job.error = (job.stderr or job.stdout or f"Process exited with code {process.returncode}")[-5000:]
                elif verify is not None and not verify(process.returncode or 0, job.stdout, job.stderr):
                    with job.lock:
                        job.state = "failed"
                        job.error = "Process exited successfully but its output could not be verified."
                else:
                    with job.lock:
                        job.state = "completed"
                        job.result = {"returnCode": process.returncode}
            except subprocess.TimeoutExpired:
                job.cancel_event.set()
                self._stop_tree(process)
                process.wait()
                for reader in readers:
                    reader.join(timeout=2)
                with job.lock:
                    job.state = "failed"
                    job.error = f"Process exceeded timeout of {timeout} seconds."
            except Exception as exc:
                with job.lock:
                    job.state = "failed"
                    job.error = str(exc)
            finally:
                with job.lock:
                    job.finished_at = _now()

        job.thread = threading.Thread(target=monitor, name=f"hyperfame-{name}", daemon=True)
        job.thread.start()
        return {"success": True, "jobId": job.job_id, "state": "running", "pid": process.pid}

    @staticmethod
    def _stop_tree(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True, text=True, timeout=10, check=False,
                )
            else:
                import signal
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
            except OSError:
                pass


    def shutdown(self, *, wait_seconds: float = 8.0) -> dict[str, Any]:
        """Stop only jobs owned by this manager before its host process exits.

        Callable jobs receive their cancellation event. Subprocess jobs have
        their owned process tree stopped, then all workers are joined within a
        single bounded shutdown window.
        """
        import time

        timeout = max(0.1, float(wait_seconds))
        deadline = time.monotonic() + timeout
        with self._lock:
            jobs = list(self._jobs.values())

        active_states = {"queued", "running", "cancelling"}
        active = []
        for job in jobs:
            with job.lock:
                is_active = job.state in active_states
                if is_active:
                    job.cancel_event.set()
            if not is_active:
                continue
            active.append(job)
            process = job.process
            if process is not None and process.poll() is None:
                self._stop_tree(process)

        for job in active:
            worker = job.thread
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=max(0.0, deadline - time.monotonic()))
            worker_alive = worker is not None and worker.is_alive()
            process_alive = job.process is not None and job.process.poll() is None
            if not worker_alive and not process_alive:
                with job.lock:
                    if job.state in active_states:
                        job.state = "cancelled"
                        job.finished_at = job.finished_at or _now()
            elif job.state in active_states:
                with job.lock:
                    job.state = "cancelling"

        pending = [
            job.job_id for job in active
            if (job.thread is not None and job.thread.is_alive())
            or (job.process is not None and job.process.poll() is None)
        ]
        return {
            "success": not pending,
            "stoppedJobs": len(active) - len(pending),
            "pendingJobs": pending,
            "ownedJobs": len(jobs),
        }

    def cancel(self, job_id: str, *, wait_seconds: float = 10.0) -> dict[str, Any]:
        job = self.get(job_id)
        if job is None:
            return {"success": False, "error": f"Unknown process-local job: {job_id}"}
        job.cancel_event.set()
        process = job.process
        if process is not None:
            self._stop_tree(process)
        if job.thread is not None and job.thread is not threading.current_thread():
            job.thread.join(timeout=max(0.1, wait_seconds))
        snapshot = self._snapshot(job)
        if snapshot["state"] in {"queued", "running"}:
            with job.lock:
                job.state = "cancelling"
            snapshot = self._snapshot(job)
        return {"success": True, **snapshot}
