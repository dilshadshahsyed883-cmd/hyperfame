"""Smoke-test the bundled original Concat MCP binary and its headless tool catalogue."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


REQUIRED = {
    "export_start", "export_status", "export_wait", "export_cancel",
    "preview_frame", "preview_frames", "media_visual_previews",
    "preview_frames_start", "preview_frames_status", "preview_frames_cancel",
    "preview_frames_resume",
}


def request(process: subprocess.Popen, request_id: int, method: str, params: dict) -> dict:
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(json.dumps({
        "jsonrpc": "2.0", "id": request_id, "method": method, "params": params,
    }, separators=(",", ":")) + "\n")
    process.stdin.flush()
    while True:
        line = process.stdout.readline()
        if not line:
            raise RuntimeError(f"concat-mcp exited while handling {method}.")
        message = json.loads(line)
        if message.get("id") != request_id:
            continue
        if "error" in message:
            raise RuntimeError(f"{method} failed: {message['error']}")
        result = message.get("result")
        if not isinstance(result, dict):
            raise RuntimeError(f"{method} returned no result object.")
        return result


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: smoke_test_concat_mcp.py path/to/concat-mcp.exe")
    executable = Path(sys.argv[1]).expanduser().resolve()
    if not executable.is_file():
        raise SystemExit(f"Native Concat MCP executable not found: {executable}")
    with tempfile.TemporaryDirectory(prefix="hyperfame-concat-smoke-") as root:
        env = os.environ.copy()
        env["CONCAT_MCP_ROOTS"] = root
        process = subprocess.Popen(
            [str(executable), "headless"],
            cwd=str(executable.parent),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        try:
            request(process, 1, "initialize", {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "HyperFame-native-smoke", "version": "1"},
            })
            assert process.stdin is not None
            process.stdin.write(json.dumps({
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }) + "\n")
            process.stdin.flush()

            cursor = None
            names: set[str] = set()
            request_id = 2
            while True:
                params = {"cursor": cursor} if cursor else {}
                page = request(process, request_id, "tools/list", params)
                request_id += 1
                for tool in page.get("tools", []):
                    if isinstance(tool, dict) and isinstance(tool.get("name"), str):
                        names.add(tool["name"])
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            missing = sorted(REQUIRED - names)
            if missing:
                raise RuntimeError(f"Native Concat headless catalogue is missing: {', '.join(missing)}")
            print(f"Native Concat MCP started successfully; all {len(REQUIRED)} export/preview tools are present.")
            return 0
        finally:
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
