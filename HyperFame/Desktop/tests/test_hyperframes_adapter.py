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
