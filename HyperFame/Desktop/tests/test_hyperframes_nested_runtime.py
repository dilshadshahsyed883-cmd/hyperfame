from __future__ import annotations

from pathlib import Path

from hyperfame.integrations.hyperframes.project_sync import (
    GSAP_RUNTIME_URL,
    _ensure_gsap_loader,
    _nested_compositions_fingerprint,
    _nested_compositions_require_gsap,
)
from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig


def _write_composition(workspace: Path, script: str) -> Path:
    folder = workspace / "compositions"
    folder.mkdir(parents=True, exist_ok=True)
    composition = folder / "jh-title-package.html"
    composition.write_text(
        '<html><body><template>'
        '<div id="root" data-composition-id="jh-title-package"></div>'
        f"{script}"
        "</template></body></html>",
        encoding="utf-8",
    )
    return composition


def test_nested_inline_gsap_composition_requires_root_gsap_loader(tmp_path):
    workspace = tmp_path / ".hyperfame" / "hyperframes"
    _write_composition(
        workspace,
        '<script>const timeline = gsap.timeline({ paused: true });</script>',
    )

    assert _nested_compositions_require_gsap(workspace) is True

    index = "<html><head></head><body></body></html>"
    prepared = _ensure_gsap_loader(index, required=True)

    assert GSAP_RUNTIME_URL in prepared
    assert prepared.index(GSAP_RUNTIME_URL) < prepared.index("<body")
    assert _ensure_gsap_loader(prepared, required=True) == prepared


def test_nested_external_local_gsap_bundle_is_detected(tmp_path):
    workspace = tmp_path / ".hyperfame" / "hyperframes"
    composition = _write_composition(
        workspace,
        '<script src="./jh-title-package.js"></script>',
    )
    (composition.parent / "jh-title-package.js").write_text(
        "const timeline = gsap.timeline({ paused: true });",
        encoding="utf-8",
    )

    assert _nested_compositions_require_gsap(workspace) is True


def test_remote_nested_javascript_bundle_is_treated_as_gsap_dependent(tmp_path):
    workspace = tmp_path / ".hyperfame" / "hyperframes"
    _write_composition(
        workspace,
        '<script src="https://cdn.example.test/title-bundle.min.js"></script>',
    )

    assert _nested_compositions_require_gsap(workspace) is True


def test_nested_composition_fingerprint_changes_when_script_changes(tmp_path):
    workspace = tmp_path / ".hyperfame" / "hyperframes"
    composition = _write_composition(workspace, "<style>#root { opacity: 1; }</style>")
    script = composition.parent / "jh-title-package.js"
    script.write_text("window.first = true;", encoding="utf-8")
    before = _nested_compositions_fingerprint(workspace)

    script.write_text("window.second = true;", encoding="utf-8")

    assert _nested_compositions_fingerprint(workspace) != before


def test_hyperframes_render_uses_strict_correctness_gate(tmp_path):
    arguments = HyperFramesRenderConfig().to_arguments(tmp_path / "render.mp4")

    assert arguments[0] == "render"
    assert "--strict" in arguments
