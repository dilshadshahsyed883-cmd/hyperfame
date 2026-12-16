# SPDX-License-Identifier: AGPL-3.0-or-later
"""Focused acceptance tests for Agent 1's Headless MCP foundation.

Run from HyperFame/Desktop:
    python -m unittest discover -s tests/headless_mcp -v
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from hyperfame.modules.headless_mcp import HeadlessMCPError, ToolRegistry, build_services, register_tools
from hyperfame.modules.headless_mcp.tools import validate_arguments


EXPECTED_TOOLS = {
    "concat_version", "project_list", "project_recent_list", "project_delete",
    "project_remove_from_recent", "project_create", "project_open", "project_save",
    "project_close", "project_summary", "editing_capabilities", "editor_readiness",
    "project_get", "project_set_video", "filesystem_roots", "filesystem_list",
    "filesystem_inspect", "filesystem_search", "filesystem_read", "filesystem_metadata",
    "filesystem_hash", "filesystem_mkdir", "filesystem_copy", "filesystem_write",
    "filesystem_move", "filesystem_rename", "filesystem_delete", "media_probe",
    "media_import", "media_inventory",
}


class HeadlessMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.services = build_services(roots=[self.root], logger=None)
        self.registry = ToolRegistry()
        self.registered = register_tools(self.registry, self.services)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, tool_name, **args):
        return self.registry.call_tool(tool_name, args)

    def create_project(self, name="Sample"):
        return self.call("project_create", location=str(self.root), name=name)

    def test_discovery_has_exactly_30_unique_tools(self):
        discovered = self.registry.list_tools()
        names = [tool["name"] for tool in discovered]
        self.assertEqual(len(names), 30)
        self.assertEqual(len(set(names)), 30)
        self.assertEqual(set(names), EXPECTED_TOOLS)
        self.assertEqual(set(self.registered), EXPECTED_TOOLS)
        for item in discovered:
            self.assertEqual(item["inputSchema"]["type"], "object")
            self.assertIn("properties", item["inputSchema"])

    def test_schema_validation_rejects_missing_unknown_and_wrong_types(self):
        schema = self.registry.tools["project_create"].input_schema
        with self.assertRaises(HeadlessMCPError):
            validate_arguments(schema, {"name": "Missing location"}, "project_create")
        with self.assertRaises(HeadlessMCPError):
            validate_arguments(schema, {"location": str(self.root), "name": "X", "unknown": True}, "project_create")
        with self.assertRaises(HeadlessMCPError):
            validate_arguments(self.registry.tools["filesystem_delete"].input_schema,
                               {"path": str(self.root / "x"), "confirm": False}, "filesystem_delete")

    def test_project_create_open_get_save_revision_and_close(self):
        created = self.create_project()
        project_path = created["project"]["path"]
        self.assertTrue((Path(project_path) / "hyperfame.project.json").is_file())
        initial = self.call("project_get", path=project_path)
        self.assertIn("revision", initial)
        changed = self.call("project_set_video", path=project_path, video={
            "width": 1280, "height": 720, "rateNum": 30000, "rateDen": 1001, "colorSpace": "hlg",
        })
        self.assertNotEqual(initial["revision"], changed["revision"])
        self.assertEqual(changed["colorSpace"], "hlg")
        self.assertEqual(self.services.projects.revision(project_path), changed["revision"])
        self.assertTrue(self.services.projects.validate(project_path, changed["revision"])["valid"])
        with self.assertRaises(HeadlessMCPError):
            self.services.projects.validate(project_path, initial["revision"])
        saved = self.call("project_save", path=project_path, name="Renamed Sample")
        self.assertEqual(saved["project"]["name"], "Renamed Sample")
        closed = self.call("project_close", path=project_path, save=False)
        self.assertTrue(closed["closed"])
        reopened = self.call("project_open", path=project_path)
        self.assertEqual(reopened["project"]["name"], "Renamed Sample")
        self.assertEqual(reopened["project"]["fps"], 30000 / 1001)

    def test_project_save_detects_external_disk_revision_conflict(self):
        created = self.create_project()
        project_path = Path(created["project"]["path"])
        manifest = project_path / "hyperfame.project.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["metadata"]["external_change"] = True
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(HeadlessMCPError) as context:
            self.call("project_save", path=str(project_path))
        self.assertEqual(context.exception.code, "conflict")

    def test_recent_history_and_missing_entry_removal(self):
        location = self.root / "nested-projects"
        location.mkdir()
        created = self.call("project_create", location=str(location), name="History")
        project_path = Path(created["project"]["path"])
        self.call("project_close", path=str(project_path))
        shutil.rmtree(location)
        history = self.call("project_recent_list")
        row = next(item for item in history["projects"] if item["path"] == str(project_path))
        self.assertFalse(row["present"])
        removed = self.call("project_remove_from_recent", path=str(project_path), confirm=True)
        self.assertTrue(removed["removedFromRecent"])
        self.assertFalse(removed["filesDeleted"])

    def test_project_delete_is_confirmed_and_recoverable(self):
        created = self.create_project("Trash Me")
        project_path = Path(created["project"]["path"])
        self.call("project_close", path=str(project_path))
        result = self.call("project_delete", path=str(project_path), expectedName="Trash Me", confirm=True)
        self.assertTrue(result["recoverable"])
        self.assertFalse(project_path.exists())
        self.assertTrue(Path(result["trashPath"]).is_dir())

    def test_filesystem_read_write_hash_copy_move_rename_and_trash(self):
        source = self.root / "source.txt"
        payload = "HyperFame Headless\n"
        written = self.call("filesystem_write", path=str(source), content=payload, confirm=True)
        self.assertEqual(written["sha256"], self.call("filesystem_hash", path=str(source))["sha256"])
        self.assertEqual(payload, self.call("filesystem_read", path=str(source))["content"])
        copied_path = self.root / "copy.txt"
        self.call("filesystem_copy", path=str(source), destination=str(copied_path), confirm=True)
        moved_path = self.root / "moved.txt"
        self.call("filesystem_move", path=str(copied_path), destination=str(moved_path), confirm=True)
        renamed_path = self.root / "renamed.txt"
        self.call("filesystem_rename", path=str(moved_path), destination=str(renamed_path), confirm=True)
        self.assertTrue(renamed_path.is_file())
        trashed = self.call("filesystem_delete", path=str(renamed_path), confirm=True)
        self.assertTrue(trashed["recoverable"])
        self.assertTrue(Path(trashed["trashPath"]).is_file())

    def test_filesystem_list_inspect_search_and_mkdir(self):
        folder = self.root / "folder"
        self.call("filesystem_mkdir", path=str(folder), confirm=True)
        (folder / "notes.md").write_text("timeline and captions", encoding="utf-8")
        listing = self.call("filesystem_list", path=str(folder))
        self.assertEqual(listing["total"], 1)
        inspection = self.call("filesystem_inspect", path=str(folder), maxEntries=20)
        self.assertEqual(inspection["files"], 1)
        search = self.call("filesystem_search", path=str(folder), keyword="captions")
        self.assertEqual(search["totalMatches"], 1)

    def test_filesystem_root_authorization_and_symlink_rejection(self):
        outside = Path(tempfile.gettempdir()) / f"hyperfame-outside-{os.getpid()}.txt"
        outside.write_text("outside", encoding="utf-8")
        try:
            with self.assertRaises(HeadlessMCPError):
                self.call("filesystem_read", path=str(outside))
        finally:
            outside.unlink(missing_ok=True)
        target = self.root / "target.txt"
        target.write_text("safe", encoding="utf-8")
        link = self.root / "linked.txt"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation is unavailable in this environment.")
        with self.assertRaises(HeadlessMCPError):
            self.call("filesystem_read", path=str(link))

    def test_media_probe_and_import(self):
        created = self.create_project("Media")
        project_path = created["project"]["path"]
        audio_path = self.root / "tone.wav"
        with wave.open(str(audio_path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(struct.pack("<h", 0) * 800)
        probe = self.call("media_probe", path=str(audio_path))
        self.assertEqual(probe["mediaType"], "audio")
        linked = self.call("media_import", path=project_path, file=str(audio_path), copyToProject=False)
        self.assertTrue(Path(linked["asset"]["path"]).is_absolute())
        imported = self.call("media_import", path=project_path, file=str(audio_path), copyToProject=True)
        self.assertEqual(linked["createdId"], imported["createdId"])
        self.assertEqual(imported["asset"]["asset_id"], imported["createdId"])
        self.assertEqual(imported["asset"]["media_type"], "audio")
        self.assertIn("relative_path", imported["asset"])
        self.assertFalse(Path(imported["asset"]["path"]).is_absolute())
        self.assertTrue((Path(project_path) / imported["asset"]["path"]).is_file())
        self.assertTrue(audio_path.is_file(), "source media must remain unchanged")
        duplicate = self.call("media_import", path=project_path, file=str(audio_path), copyToProject=True)
        self.assertTrue(duplicate["alreadyImported"])
        self.assertEqual(imported["createdId"], duplicate["createdId"])

    def test_media_inventory_pages_statuses_duplicates_and_rejects_stale_files(self):
        created = self.create_project("Inventory")
        project_path = created["project"]["path"]
        clips = self.root / "Inventory" / "Clips"
        clips.mkdir()
        used_file = clips / "used.wav"
        unused_duplicate = clips / "unused.wav"
        for target in (used_file, unused_duplicate):
            with wave.open(str(target), "wb") as stream:
                stream.setnchannels(1)
                stream.setsampwidth(2)
                stream.setframerate(8000)
                stream.writeframes(struct.pack("<h", 0) * 800)

        imported = self.call(
            "media_import", path=project_path, file=str(used_file), copyToProject=False
        )
        session = self.services.projects._session(project_path)
        session.document.setdefault("timeline", {})["clips"] = [
            {"asset_id": imported["createdId"], "kind": "audio"}
        ]
        session.document.setdefault("assets", []).append({
            "asset_id": "unused-duplicate",
            "path": str(unused_duplicate),
            "relative_path": "Clips/unused.wav",
            "filename": "unused.wav",
            "media_type": "audio",
            "extension": ".wav",
            "size_bytes": unused_duplicate.stat().st_size,
        })
        session.document["assets"].append({
            "asset_id": "missing-asset",
            "path": "Clips/missing.wav",
            "relative_path": "Clips/missing.wav",
            "filename": "missing.wav",
            "media_type": "audio",
            "extension": ".wav",
            "size_bytes": 123,
        })

        first = self.call("media_inventory", path=project_path, limit=2)
        self.assertEqual(first["counts"]["used"], 1)
        self.assertEqual(first["counts"]["unused"], 1)
        self.assertEqual(first["counts"]["missing"], 1)
        self.assertEqual(first["counts"]["duplicateGroups"], 1)
        self.assertTrue(first["duplicateGroups"][0]["verified"])
        self.assertTrue(first["inventoryRevision"])
        self.assertIsNotNone(first["nextOffset"])

        second = self.call(
            "media_inventory", path=project_path, offset=first["nextOffset"], limit=2,
            expectedProjectRevision=first["projectRevision"],
            expectedInventoryRevision=first["inventoryRevision"],
        )
        self.assertEqual(second["inventoryRevision"], first["inventoryRevision"])
        self.assertTrue(used_file.is_file())
        self.assertTrue(unused_duplicate.is_file())

        unused_duplicate.write_bytes(b"changed-content-size")
        with self.assertRaises(HeadlessMCPError) as context:
            self.call(
                "media_inventory", path=project_path, offset=second["nextOffset"] or 2,
                expectedProjectRevision=first["projectRevision"],
                expectedInventoryRevision=first["inventoryRevision"],
            )
        self.assertEqual(context.exception.code, "conflict")

    def test_remaining_project_and_filesystem_discovery_tools(self):
        created = self.create_project("Summary")
        project_path = created["project"]["path"]
        self.assertEqual(self.call("project_list")["projects"][0]["path"], project_path)
        summary = self.call("project_summary", path=project_path, groupOffset=0, groupLimit=10)
        self.assertEqual(summary["project"]["name"], "Summary")
        self.assertEqual(summary["clipCount"], 0)
        capabilities = self.call("editing_capabilities")
        self.assertEqual(len(capabilities["implementedTools"]), 30)
        self.assertTrue(capabilities["domains"]["mediaInventory"])
        self.assertFalse(capabilities["domains"]["timelineEditing"])
        roots = self.call("filesystem_roots")
        self.assertEqual(roots["roots"][0]["path"], str(self.root))
        note = self.root / "inspect.txt"
        note.write_text("authorized workspace", encoding="utf-8")
        metadata = self.call("filesystem_metadata", path=str(note))
        self.assertEqual(metadata["kind"], "file")
        self.assertEqual(metadata["sizeBytes"], len("authorized workspace"))

    def test_filesystem_continuation_cursor_is_bound_and_resumable(self):
        for index in range(7):
            (self.root / f"item-{index}.txt").write_text(f"row {index}", encoding="utf-8")
        first = self.call("filesystem_list", path=str(self.root), resume=True, limit=3, maxEntries=100)
        self.assertEqual(len(first["entries"]), 3)
        self.assertTrue(first["nextScanCursor"])
        second = self.call("filesystem_list", path=str(self.root), resume=True, limit=3,
                           maxEntries=100, scanCursor=first["nextScanCursor"])
        self.assertEqual(len(second["entries"]), 3)
        self.assertNotEqual(first["entries"][0]["path"], second["entries"][0]["path"])
        with self.assertRaises(HeadlessMCPError):
            self.call("filesystem_list", path=str(self.root), resume=True,
                      limit=3, maxEntries=100, scanCursor=first["nextScanCursor"] + "tampered")

        inspect_first = self.call("filesystem_inspect", path=str(self.root), resume=True,
                                  countsOnly=True, maxEntries=2)
        self.assertTrue(inspect_first["partial"])
        inspect_second = self.call("filesystem_inspect", path=str(self.root), resume=True,
                                   countsOnly=True, maxEntries=2,
                                   scanCursor=inspect_first["nextScanCursor"])
        self.assertGreaterEqual(inspect_second["processedEntries"], inspect_first["processedEntries"])

        search_first = self.call("filesystem_search", path=str(self.root), filename="item",
                                 resume=True, limit=2, maxEntries=100)
        self.assertEqual(len(search_first["matches"]), 2)
        self.assertTrue(search_first["nextScanCursor"])
        search_second = self.call("filesystem_search", path=str(self.root), filename="item",
                                  resume=True, limit=2, maxEntries=100,
                                  scanCursor=search_first["nextScanCursor"])
        self.assertEqual(len(search_second["matches"]), 2)
        self.assertNotEqual(search_first["matches"][0]["path"], search_second["matches"][0]["path"])

    def test_readiness_and_version_are_explicitly_headless(self):
        version = self.call("concat_version")
        readiness = self.call("editor_readiness")
        self.assertEqual(version["mcp"]["mode"], "headless")
        self.assertFalse(readiness["guiStateSupported"])
        self.assertTrue(readiness["ready"])

    def test_importing_headless_services_does_not_load_pyside(self):
        # Isolate the import check: pytest may already have imported the desktop UI
        # while collecting the C Builder widget tests in this process.
        import subprocess
        import sys

        script = (
            "import sys; "
            "from hyperfame.modules.headless_mcp import build_services, ToolRegistry, register_tools; "
            "from hyperfame.modules.headless_mcp.tools import validate_arguments; "
            "assert 'PySide6' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=False,
            env=os.environ.copy(),
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


    def test_shared_server_registry_includes_headless_engine_tools(self):
        from hyperfame.modules.headless_engines.catalog import TOOLS, NATIVE_EXPORT_PREVIEW_TOOL_NAMES
        from hyperfame.modules.headless_production import TOOL_NAMES as PRODUCTION_TOOL_NAMES
        from hyperfame.modules.headless_mcp.server import create_registry

        registry, services = create_registry()
        expected = 30 + len(TOOLS) - len(NATIVE_EXPORT_PREVIEW_TOOL_NAMES) + len(PRODUCTION_TOOL_NAMES)
        self.assertEqual(len(services.capabilities), expected)
        self.assertEqual(len(registry.list_tools()), expected)
        registered = set(registry.tools)
        self.assertTrue(all(
            item.name in registered for item in TOOLS
            if item.name not in NATIVE_EXPORT_PREVIEW_TOOL_NAMES
        ))
        self.assertTrue(set(PRODUCTION_TOOL_NAMES).issubset(registered))
        self.assertTrue(set(EXPECTED_TOOLS).issubset(registered))

    def test_native_preview_images_are_returned_as_mcp_image_content(self):
        try:
            from mcp.types import ImageContent, TextContent
        except ImportError:
            self.skipTest("The optional MCP SDK is not installed in this desktop-only test environment.")
        from hyperfame.modules.headless_mcp.server import _tool_response_content

        blocks = _tool_response_content({
            "ok": True,
            "result": {
                "verified": True,
                "content": [
                    {"type": "text", "text": "Preview ready"},
                    {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"},
                ],
            },
        }, TextContent, ImageContent)
        self.assertEqual(len(blocks), 2)
        self.assertIsInstance(blocks[0], TextContent)
        self.assertIsInstance(blocks[1], ImageContent)
        self.assertEqual(blocks[1].data, "aGVsbG8=")
        payload = json.loads(blocks[0].text)
        self.assertEqual(payload["result"]["content"][1]["mimeType"], "image/png")
        self.assertNotIn("data", payload["result"]["content"][1])


if __name__ == "__main__":
    unittest.main()
