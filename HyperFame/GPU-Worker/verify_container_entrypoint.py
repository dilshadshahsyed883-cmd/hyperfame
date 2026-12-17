"""Verify the built HyperFame GPU Worker container entrypoint over loopback."""
import json
import os
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18080"
EXPECTED = os.environ["EXPECTED_SOURCE_SHA"]
TOKEN = os.environ["SMOKE_TOKEN"]


def get(path: str, authenticated: bool = False):
    headers = {"Authorization": "Bearer " + TOKEN} if authenticated else {}
    request = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


for attempt in range(40):
    try:
        code, result = get("/health/live")
        if code == 200 and result.get("ok") is True:
            break
    except (OSError, ValueError):
        pass
    time.sleep(2)
else:
    raise RuntimeError("Built HyperFame GPU Worker entrypoint did not become live")

assert get("/api/capabilities")[0] == 401
code, capabilities = get("/api/capabilities", True)
assert code == 200
assert capabilities["source_sha"] == EXPECTED
assert capabilities["render_contract"] == {
    "id": "concat-cuda-hybrid-v1",
    "version": 2,
}
code, readiness = get("/health/ready")
assert code in (200, 503)
assert readiness["cuda_stage1"] is True
assert readiness["native_vulkan"] is False
assert get("/api/config/concurrency", True)[0] == 200
print(
    "HyperFame GPU Worker container entrypoint, liveness, authentication, "
    "source SHA and render contract: PASS. Physical GPU remains unverified."
)
