"""Cancellable subprocess entry point for the original GPU ZIP packager."""
from __future__ import annotations

import argparse
import json
import sys

from hyperfame.core.project import load_project
from hyperfame.integrations.gpu_worker.bundle import prepare_project_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        root, project = load_project(args.project)
        result = prepare_project_bundle(root, project, args.output)
        summary = {
            key: result.get(key) for key in (
                "path", "bytes", "sha256", "bundle_version", "project_file",
                "render_contract", "round_trip_verified", "media_count", "clip_count",
            ) if key in result
        }
        print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")), flush=True)
        return 0 if result.get("round_trip_verified") else 2
    except Exception as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
