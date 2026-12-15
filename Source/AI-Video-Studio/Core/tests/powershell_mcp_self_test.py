from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile
import types
import zipfile


class _FakeFastMCP:
    def __init__(self, name):
        self.name = name
        self.registered = {}

    def tool(self):
        def decorate(fn):
            self.registered[fn.__name__] = fn
            return fn
        return decorate

    def run(self, *args, **kwargs):
        raise RuntimeError("Self-test does not start the MCP transport.")


fake_mcp_pkg = types.ModuleType("mcp")
fake_mcp_server = types.ModuleType("mcp.server")
fake_fastmcp = types.ModuleType("mcp.server.fastmcp")
fake_fastmcp.FastMCP = _FakeFastMCP
fake_fastmcp.Image = lambda **kwargs: kwargs
sys.modules.setdefault("mcp", fake_mcp_pkg)
sys.modules.setdefault("mcp.server", fake_mcp_server)
sys.modules["mcp.server.fastmcp"] = fake_fastmcp

server_file = pathlib.Path(__file__).parent.parent / "powershell_mcp" / "server.py"
spec = importlib.util.spec_from_file_location("powershell_mcp_selftest_server", server_file)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

required = {
    "run_powershell", "get_system_info", "list_directory", "read_text_file",
    "write_text_file", "create_directory", "launch_application", "get_processes",
    "stop_process", "take_screenshot", "get_screen_size", "move_mouse", "click_mouse",
    "type_text", "press_keys", "scroll_mouse", "get_clipboard_text", "set_clipboard_text",
    "list_windows", "focus_window", "list_ui_elements", "click_ui_element", "set_ui_text",
    "browser_launch", "browser_navigate", "browser_snapshot", "browser_click", "browser_fill",
    "browser_screenshot", "browser_list_tabs", "browser_switch_tab", "browser_close",
    "ocr_screenshot", "get_system_diagnostics", "get_file_metadata", "search_files",
    "copy_file", "move_file", "rename_file", "create_zip_archive", "extract_zip_archive",
    "run_verified_workflow"
}
registered = set(module.mcp.registered)
assert required <= registered, f"Missing registered tools: {sorted(required - registered)}"

with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    source = root / "source.txt"
    source.write_text("PowerShell MCP advanced self-test", encoding="utf-8")

    meta = module.get_file_metadata(str(source))
    assert meta["success"] and meta["size_bytes"] > 0

    search = module.search_files(str(root), "*.txt", 20, 3)
    assert search["success"] and any(x["name"] == "source.txt" for x in search["matches"])

    no_confirm = module.copy_file(str(source), str(root / "copy.txt"))
    assert not no_confirm["success"] and "confirm=true" in no_confirm["error"]

    copied = module.copy_file(str(source), str(root / "copy.txt"), confirm=True)
    assert copied["success"] and (root / "copy.txt").read_text(encoding="utf-8") == source.read_text(encoding="utf-8")

    renamed = module.rename_file(str(root / "copy.txt"), "renamed.txt", confirm=True)
    assert renamed["success"] and (root / "renamed.txt").exists()

    archive = root / "files.zip"
    zipped = module.create_zip_archive([str(source), str(root / "renamed.txt")], str(archive), confirm=True)
    assert zipped["success"] and zipfile.is_zipfile(archive)

    extracted = root / "extract"
    unzipped = module.extract_zip_archive(str(archive), str(extracted), confirm=True)
    assert unzipped["success"] and (extracted / "source.txt").exists() and (extracted / "renamed.txt").exists()

    # ZIP path traversal must be rejected before writing anything outside the destination.
    malicious = root / "malicious.zip"
    with zipfile.ZipFile(malicious, "w") as zf:
        zf.writestr("../escaped.txt", "no")
    bad_extract = module.extract_zip_archive(str(malicious), str(root / "safe"), confirm=True)
    assert not bad_extract["success"] and "Unsafe archive path" in bad_extract["error"]
    assert not (root / "escaped.txt").exists()

    duplicate_zip = root / "duplicate.zip"
    with zipfile.ZipFile(duplicate_zip, "w") as zf:
        zf.writestr("same.txt", "first")
        zf.writestr("same.txt", "second")
    duplicate_result = module.extract_zip_archive(
        str(duplicate_zip), str(root / "duplicate-out"), confirm=True
    )
    assert not duplicate_result["success"] and "Duplicate archive destination" in duplicate_result["error"]

    too_many_steps = module.run_verified_workflow(
        [{"action": "wait", "args": {"seconds": 0}} for _ in range(13)]
    )
    assert not too_many_steps["success"] and "12 workflow steps" in too_many_steps["error"]

    unapproved_workflow = module.run_verified_workflow(
        [{"action": "create_directory", "args": {"path": str(root / "not-created")}}]
    )
    assert not unapproved_workflow["success"]
    assert not (root / "not-created").exists()

    safe_workflow = module.run_verified_workflow(
        [{"action": "wait", "args": {"seconds": 0}}]
    )
    assert safe_workflow["success"] and safe_workflow["steps_succeeded"] == 1

    same_path = module.copy_file(str(source), str(source), overwrite=True, confirm=True)
    assert not same_path["success"] and "same file" in same_path["error"]

print("PASS: MCP tool registration")
print("PASS: file metadata and bounded search")
print("PASS: confirmation gate on file modifications")
print("PASS: copy and rename")
print("PASS: ZIP creation and safe extraction")
print("PASS: ZIP path traversal rejection")
print("PASS: source/destination collision rejection")
print("PASS: duplicate ZIP entry rejection")
print("PASS: workflow limits, allowlist and confirmation gate")
