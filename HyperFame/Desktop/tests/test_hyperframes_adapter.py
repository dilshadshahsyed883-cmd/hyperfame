from __future__ import annotations

from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter


def test_official_preview_command_stays_embedded_and_emits_json(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    adapter = HyperFramesAdapter()
    monkeypatch.setattr(adapter, "executable", lambda: "/usr/bin/hyperframes")

    command, working_directory = adapter.preview_command(tmp_path)

    assert command == [
        "/usr/bin/hyperframes",
        "preview",
        "--foreground",
        "--no-open",
        "--json",
    ]
    assert working_directory == tmp_path.resolve()


def test_managed_cli_and_node_are_selected_without_global_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    runtime = tmp_path / "HyperFame" / "runtime"
    node = runtime / "node" / "node.exe"
    node.parent.mkdir(parents=True)
    node.touch()
    cli = runtime / "hyperframes-cli" / "0.10.46" / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
    cli.parent.mkdir(parents=True)
    cli.touch()
    marker = runtime / "hyperframes-cli" / "active.txt"
    marker.write_text("0.10.46", encoding="ascii")
    adapter = HyperFramesAdapter()
    assert adapter.executable() == str(cli)
    assert adapter.command(["render"]) == [str(node), str(cli), "render"]
    explicit = tmp_path / "explicit.exe"
    explicit.touch()
    assert HyperFramesAdapter(str(explicit)).executable() == str(explicit.resolve())
    marker.write_text("../invalid", encoding="ascii")
    assert adapter._managed_cli() is None
