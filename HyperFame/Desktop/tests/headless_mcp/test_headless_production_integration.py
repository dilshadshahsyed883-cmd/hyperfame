"""End-to-end registration and project-session integration for Agent 2 tools."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from hyperfame.modules.headless_mcp.services import HeadlessMCPError, build_services
from hyperfame.modules.headless_mcp.tools import ToolRegistry, register_tools as register_core_tools
from hyperfame.modules.headless_production import register_tools as register_production_tools


class HeadlessProductionIntegrationTests(unittest.TestCase):
    def test_shared_registry_and_native_project_session(self):
        configured_roots = [
            item for item in os.environ.get("HYPERFAME_MCP_ROOTS", "").split(os.pathsep)
            if item.strip()
        ]
        workspace_root = (
            Path(configured_roots[0]).expanduser().resolve()
            if configured_roots else Path(tempfile.gettempdir()).resolve()
        )
        workspace_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=workspace_root) as temporary:
            root = Path(temporary).resolve()
            services = build_services(roots=[workspace_root])
            registry = ToolRegistry()

            core_names = register_core_tools(registry, services)
            production_names = register_production_tools(registry, services)
            names = [tool["name"] for tool in registry.list_tools()]

            self.assertEqual(len(core_names), 30)
            self.assertEqual(len(production_names), 46)
            self.assertEqual(len(names), 76)
            self.assertEqual(len(set(names)), 76)
            self.assertEqual(len(services.capabilities), 76)

            created = services.projects.create(str(root), "Agent 2 Integration")
            project_path = created["project"]["path"]
            current = services.projects.get(project_path)
            revision = current["revision"]

            result = registry.call_tool(
                "track_add",
                {
                    "path": project_path,
                    "expectedRevision": revision,
                    "name": "Video 1",
                    "kind": "video",
                },
            )

            self.assertTrue(result["success"])
            updated = services.projects.get(project_path)
            tracks = updated["project"]["timeline"]["tracks"]
            self.assertEqual(len(tracks), 1)
            self.assertEqual(tracks[0]["name"], "Video 1")
            self.assertEqual(updated["revision"], result["revision"])

            with self.assertRaises(HeadlessMCPError):
                registry.call_tool(
                    "track_add",
                    {
                        "path": project_path,
                        "expectedRevision": revision,
                        "name": "Stale Track",
                        "kind": "video",
                    },
                )
            self.assertEqual(len(services.projects.get(project_path)["project"]["timeline"]["tracks"]), 1)


if __name__ == "__main__":
    unittest.main()
