from __future__ import annotations

from pathlib import Path

import pytest

from hyperfame.integrations.gpu_worker import bundle
from hyperfame.integrations.gpu_worker.client import GPUWorkerClient, GPUWorkerError


def _client():
    return GPUWorkerClient("https://gpu.example.test", "test-token")


def test_connection_info_requires_scene_builder_hybrid_contract():
    client = _client()
    responses = {
        "/health/ready": {"ok": True},
        "/api/capabilities": {
            "render_contract": {"id": "concat-cuda-hybrid-v1", "version": 2},
            "render_modes": ["cuda-stage1", "cuda-hybrid-v1"],
        },
        "/api/diagnostics/gpu": {"cuda_stage1": True, "native_vulkan": False},
        "/api/metrics/hardware": {"gpu": "NVIDIA"},
        "/api/config/concurrency": {"concurrency": 1},
    }
    client._request = lambda method, route, **kwargs: responses[route]

    result = client.connection_info()

    assert result["capabilities"]["render_modes"][-1] == "cuda-hybrid-v1"


def test_connection_info_rejects_worker_without_hybrid_contract():
    client = _client()
    responses = {
        "/health/ready": {"ok": True},
        "/api/capabilities": {
            "render_contract": {"id": "concat-cuda-hybrid-v1", "version": 1},
            "render_modes": ["cuda-stage1"],
        },
    }
    client._request = lambda method, route, **kwargs: responses[route]

    with pytest.raises(GPUWorkerError, match="not compatible"):
        client.connection_info()


def test_upload_preflights_native_manifest_before_any_upload_request(tmp_path, monkeypatch):
    archive = tmp_path / "project-gpu.zip"
    archive.write_bytes(b"bundle bytes")
    client = _client()
    requests = []

    monkeypatch.setattr(bundle, "read_bundle_manifest", lambda path: {"version": 1, "clips": []})

    def reject_manifest(manifest):
        assert manifest == {"version": 1, "clips": []}
        raise GPUWorkerError("worker rejected unsupported feature")

    client.validate_manifest = reject_manifest
    client._request = lambda method, route, **kwargs: requests.append((method, route))

    with pytest.raises(GPUWorkerError, match="rejected unsupported feature"):
        client.upload_resumable("job-1", archive)

    assert requests == []
