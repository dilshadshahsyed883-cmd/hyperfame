"""Authenticated client for the existing Scene Builder GPU worker HTTP API."""
from __future__ import annotations

import hashlib
import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable


class GPUWorkerError(RuntimeError):
    """Worker connection, protocol or job failure."""


class GPUWorkerClient:
    CHUNK_FALLBACK = 8 * 1024 * 1024

    def __init__(self, base_url: str, token: str, *, timeout: int = 60) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.token = token.strip()
        self.timeout = timeout
        parsed = urllib.parse.urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
            raise GPUWorkerError("Enter a valid worker URL, including http:// or https://.")
        if not self.token:
            raise GPUWorkerError("Enter the worker Bearer token.")

    def _url(self, route: str) -> str:
        parsed = urllib.parse.urlsplit(self.base_url)
        prefix = parsed.path.rstrip("/")
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, prefix + route, "", ""))

    def _request(
        self,
        method: str,
        route: str,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
        extra_headers: dict[str, str] | None = None,
        authenticated: bool = True,
    ) -> Any:
        headers = {"Accept": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.token
        if data is not None:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(self._url(route), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            try:
                details = json.loads(payload.decode("utf-8"))
                message = details.get("error") or details.get("errors") or details
            except (ValueError, UnicodeDecodeError):
                message = payload.decode("utf-8", errors="replace")[:500]
            raise GPUWorkerError(f"Worker HTTP {exc.code}: {message}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GPUWorkerError(f"Worker request failed: {exc}") from exc
        if not payload:
            return {}
        try:
            return json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise GPUWorkerError("Worker returned an invalid JSON response.") from exc

    def connection_info(self) -> dict[str, Any]:
        health = self._request("GET", "/health/ready", authenticated=False)
        if not health.get("ok"):
            raise GPUWorkerError(f"GPU worker is not ready: {health}")
        capabilities = self._request("GET", "/api/capabilities")
        render_contract = capabilities.get("render_contract") or {}
        render_modes = capabilities.get("render_modes") or []
        if (
            render_contract.get("id") != "concat-cuda-hybrid-v1"
            or type(render_contract.get("version")) is not int
            or render_contract["version"] != 2
            or "cuda-hybrid-v1" not in render_modes
        ):
            raise GPUWorkerError(
                "The connected worker is not compatible with HyperFame's Scene Builder "
                "CUDA hybrid contract. Update the worker image before rendering."
            )
        diagnostics = self._request("GET", "/api/diagnostics/gpu")
        hardware = self._request("GET", "/api/metrics/hardware")
        concurrency = self._request("GET", "/api/config/concurrency")
        return {
            "health": health,
            "capabilities": capabilities,
            "diagnostics": diagnostics,
            "hardware": hardware,
            "concurrency": concurrency,
        }

    def validate_manifest(self, manifest: dict[str, Any]) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/api/validate",
            data=json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode("utf-8"),
        )
        if not result.get("ok"):
            errors = result.get("errors") or ["Worker rejected this Concat manifest."]
            raise GPUWorkerError("; ".join(str(item) for item in errors))
        return result

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def upload_resumable(
        self,
        job_id: str,
        bundle_path: str | Path,
        *,
        render_mode: str = "cuda-hybrid-v1",
        progress: Callable[[int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Preflight and resume verified chunks using the Scene Builder worker API."""
        if render_mode != "cuda-hybrid-v1":
            raise GPUWorkerError(
                "HyperFame GPU bundles require the cuda-hybrid-v1 render mode."
            )
        path = Path(bundle_path).expanduser().resolve(strict=True)
        size = path.stat().st_size
        if not size:
            raise GPUWorkerError("GPU ZIP is empty.")
        digest = self._file_sha256(path)
        # Match Scene Builder's desktop flow: validate the exact bundled
        # native Concat manifest on the GPU worker before uploading any media.
        from .bundle import read_bundle_manifest

        self.validate_manifest(read_bundle_manifest(path))
        quoted = urllib.parse.quote(job_id, safe="")
        try:
            status = self._request(
                "POST",
                f"/api/uploads/{quoted}",
                data=json.dumps({
                    "size": size,
                    "sha256": digest,
                    "render_mode": render_mode,
                }).encode("utf-8"),
            )
        except GPUWorkerError as start_error:
            # The completion response may have been lost after the worker
            # accepted the job. Reconcile only when the retained job matches
            # this exact ZIP size, checksum and render mode.
            try:
                existing = self.job_status(job_id)
            except GPUWorkerError:
                raise start_error
            if (existing.get("size") == size
                    and existing.get("sha256") == digest
                    and existing.get("render_mode") == render_mode):
                if progress:
                    progress(100, "Worker already accepted this ZIP; existing job recovered.")
                return existing
            raise start_error
        chunk_size = int(status.get("chunk_size") or self.CHUNK_FALLBACK)
        total = int(status.get("total_chunks") or 0)
        if chunk_size <= 0 or total <= 0:
            raise GPUWorkerError("Worker returned an invalid resumable-upload contract.")
        uploaded = {int(index) for index in status.get("uploaded", [])}
        for index in range(total):
            if index in uploaded:
                continue
            offset = index * chunk_size
            with path.open("rb") as stream:
                stream.seek(offset)
                chunk = stream.read(min(chunk_size, size - offset))
            if not chunk:
                raise GPUWorkerError(f"Unable to read ZIP upload chunk {index}.")
            chunk_hash = hashlib.sha256(chunk).hexdigest()
            status = self._request(
                "PUT",
                f"/api/uploads/{quoted}/chunks/{index}",
                data=chunk,
                content_type="application/octet-stream",
                extra_headers={"X-Content-SHA256": chunk_hash},
            )
            uploaded.add(index)
            if progress:
                progress(round(len(uploaded) * 100 / total), f"Uploaded chunk {index + 1} of {total}")

        result = self._request("POST", f"/api/uploads/{quoted}/complete")
        if progress:
            progress(100, "Upload accepted; render job queued.")
        return result

    def job_status(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", "/api/jobs/" + urllib.parse.quote(job_id, safe=""))

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/jobs/" + urllib.parse.quote(job_id, safe="") + "/cancel",
            data=b"",
            content_type="application/json",
        )

    def download_output(self, job_id: str, destination: str | Path) -> Path:
        route = "/api/jobs/" + urllib.parse.quote(job_id, safe="") + "/output"
        request = urllib.request.Request(
            self._url(route),
            headers={"Authorization": "Bearer " + self.token},
            method="GET",
        )
        output = Path(destination).expanduser().absolute()
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(output.suffix + ".part")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                with temporary.open("wb") as writer:
                    shutil.copyfileobj(response, writer)
            temporary.replace(output)
        except urllib.error.HTTPError as exc:
            temporary.unlink(missing_ok=True)
            raise GPUWorkerError(f"Worker HTTP {exc.code}: output is not available yet.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            temporary.unlink(missing_ok=True)
            raise GPUWorkerError(f"Output download failed: {exc}") from exc
        return output
