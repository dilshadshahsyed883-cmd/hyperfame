"""Synchronize the native HyperFame timeline into an official HyperFrames project."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any

from hyperfame.core.project import save_project
from hyperfame.core.timeline import TimelineDocument

PINNED_UPSTREAM_REVISION = "3a8ff7f672d9ccc7424709f274f2520235af7ee9"
SYNC_SCHEMA_VERSION = 5
GSAP_RUNTIME_URL = "https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"
WORKSPACE_DIRECTORY = Path(".hyperfame") / "hyperframes"


class HyperFramesSyncError(RuntimeError):
    """Raised when native project data cannot be synchronized safely."""


@dataclass(frozen=True)
class HyperFramesSyncResult:
    workspace: Path
    composition_file: Path
    manifest_file: Path
    copied_assets: int
    clip_count: int


def _project_fingerprint(project: dict[str, Any]) -> str:
    """Fingerprint native project inputs while excluding sync metadata and save timestamps."""
    payload = dict(project)
    payload.pop("modified_at", None)
    metadata = payload.get("metadata", {})
    if isinstance(metadata, dict):
        metadata = dict(metadata)
        metadata.pop("hyperframes", None)
        payload["metadata"] = metadata
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()



def _discover_nested_compositions(workspace: Path) -> dict[str, Path]:
    """Find safe, self-contained custom HyperFrames compositions in the workspace."""
    folder = workspace / "compositions"
    if not folder.is_dir():
        return {}
    discovered: dict[str, Path] = {}
    for candidate in sorted(folder.glob("*.html"), key=lambda item: item.name.casefold()):
        composition_id = candidate.stem
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", composition_id) or candidate.is_symlink():
            continue
        try:
            candidate.resolve().relative_to(folder.resolve())
            source = candidate.read_text(encoding="utf-8")
        except (OSError, ValueError, UnicodeError):
            continue
        template = re.search(r"<template\b[^>]*>(.*?)</template\s*>", source, re.I | re.S)
        if template is None:
            continue
        for root_tag in re.finditer(r"<div\b[^>]*>", template.group(1), re.I | re.S):
            tag = root_tag.group(0)
            root_id = re.search(r"\bid\s*=\s*([\"'])root\1", tag, re.I)
            declared_id = re.search(r"\bdata-composition-id\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
            if root_id and declared_id and declared_id.group(2) == composition_id:
                discovered[composition_id] = candidate
                break
    return discovered




def _replace_impact_font_family(source: str) -> str:
    """Use a deterministic Google Font substitute instead of an unavailable OS font."""
    source = re.sub(
        r"(?i)(font-family\s*:\s*[^;{}]*?)\bImpact\b",
        lambda match: re.sub(r"(?i)\bImpact\b", "Anton", match.group(0)),
        source,
    )
    return re.sub(
        r"(?i)(?<![\w-])font\s*:\s*[^;{}]*?\bImpact\b",
        lambda match: re.sub(r"(?i)\bImpact\b", "Anton", match.group(0)),
        source,
    )


def _ensure_stable_composition_ids(source: str, composition_id: str) -> str:
    """Give every timed composition element a stable, editable DOM identity."""
    counter = 0

    def add_id(match: re.Match[str]) -> str:
        nonlocal counter
        tag = match.group(0)
        if not re.search(r"\bdata-(?:start|composition-id)\s*=", tag, re.I):
            return tag
        if re.search(r"(?<![\w:-])id\s*=", tag, re.I):
            return tag
        counter += 1
        suffix = "/>" if tag.endswith("/>") else ">"
        body = tag[:-2] if suffix == "/>" else tag[:-1]
        return f'{body} id="{composition_id}-scene-{counter:02d}"{suffix}'

    return re.sub(r"<[A-Za-z][^>]*>", add_id, source)


def _normalize_nested_composition_source(
    path: Path, workspace: Path, composition_id: str
) -> str:
    """Inline local CSS in the template, fix fonts and assign stable edit IDs."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""

    template = re.search(r"<template\b[^>]*>(.*?)</template\s*>", source, re.I | re.S)
    if template is None:
        return source

    content = template.group(1)
    inline_styles: list[str] = []

    def inline_local_stylesheet(match: re.Match[str]) -> str:
        tag = match.group(0)
        rel = re.search(r"""(?<![\w:-])rel\s*=\s*(["'])(.*?)\1""", tag, re.I | re.S)
        href = re.search(r"""(?<![\w:-])href\s*=\s*(["'])(.*?)\1""", tag, re.I | re.S)
        if not rel or "stylesheet" not in rel.group(2).casefold().split() or not href:
            return tag
        raw_href = href.group(2).strip().replace("\\", "/")
        if not raw_href or raw_href.startswith(("/", "//")) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw_href):
            return tag
        clean_href = raw_href.split("?", 1)[0].split("#", 1)[0]
        candidates = [(path.parent / clean_href).resolve(), (workspace / clean_href).resolve()]
        for candidate in candidates:
            try:
                candidate.relative_to(workspace.resolve())
            except (OSError, ValueError):
                continue
            if candidate.is_file() and candidate.suffix.casefold() == ".css" and not candidate.is_symlink():
                try:
                    inline_styles.append(candidate.read_text(encoding="utf-8"))
                    return ""
                except (OSError, UnicodeError):
                    return tag
        return tag

    content = re.sub(r"<link\b[^>]*>", inline_local_stylesheet, content, re.I | re.S)
    content = _replace_impact_font_family(content)
    content = _ensure_stable_composition_ids(content, composition_id)
    if inline_styles:
        style_block = "<style>\n" + "\n\n".join(
            _replace_impact_font_family(css) for css in inline_styles
        ) + "\n</style>\n"
        # The extracted template body excludes its closing tag; append the
        # inlined CSS directly instead of removing links and losing the styles.
        content = style_block + content
    return source[:template.start(1)] + content + source[template.end(1):]


def _nested_compositions_need_normalization(workspace: Path) -> bool:
    """Detect legacy linked CSS, unresolved Impact font declarations or missing IDs."""
    for composition_id, path in _discover_nested_compositions(workspace).items():
        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        normalized = _normalize_nested_composition_source(path, workspace, composition_id)
        if normalized and normalized != original:
            return True
    return False


def _normalize_nested_compositions(workspace: Path) -> None:
    """Migrate existing nested compositions without touching original source media."""
    for composition_id, path in _discover_nested_compositions(workspace).items():
        normalized = _normalize_nested_composition_source(path, workspace, composition_id)
        if not normalized:
            continue
        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if normalized != original:
            _atomic_text(path, normalized)


def _script_uses_gsap(source: str) -> bool:
    """Detect a composition script that expects the global GSAP runtime."""
    return bool(re.search(r"\bgsap\b", source, re.I))


def _has_gsap_loader(source: str) -> bool:
    return bool(re.search(r"""<script\b[^>]*\bsrc\s*=\s*(["'])[^"']*gsap[^"']*\1""", source, re.I | re.S))


def _nested_composition_uses_gsap(path: Path, workspace: Path) -> bool:
    """Inspect a template and its safe local JS dependencies for GSAP usage."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    template = re.search(r"<template\b[^>]*>(.*?)</template\s*>", source, re.I | re.S)
    if template is None:
        return False
    content = template.group(1)
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script\s*>", content, re.I | re.S):
        attributes, inline_script = match.group(1), match.group(2)
        src_match = re.search(r"""\bsrc\s*=\s*(["'])(.*?)\1""", attributes, re.I | re.S)
        if src_match is None:
            if _script_uses_gsap(inline_script):
                return True
            continue
        raw_src = src_match.group(2).strip()
        if "gsap" in raw_src.casefold():
            return True
        # Inspect only local files contained in this workspace. Never fetch or
        # execute remote URLs while preparing a project.
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw_src) or raw_src.startswith(("/", "//", "data:")):
            # A remote JavaScript bundle cannot be inspected offline; load GSAP
            # before it as a safe dependency in case that bundle uses it.
            if re.search(r"\.m?js(?:[?#]|$)", raw_src, re.I):
                return True
            continue
        local_path = (path.parent / raw_src.split("?", 1)[0].split("#", 1)[0]).resolve()
        try:
            local_path.relative_to(workspace.resolve())
            if local_path.is_file() and _script_uses_gsap(local_path.read_text(encoding="utf-8")):
                return True
        except (OSError, UnicodeError, ValueError):
            continue
    return False


def _nested_compositions_require_gsap(workspace: Path) -> bool:
    """Return true when any mounted custom composition depends on global GSAP."""
    return any(
        _nested_composition_uses_gsap(path, workspace)
        for path in _discover_nested_compositions(workspace).values()
    )


def _nested_compositions_fingerprint(workspace: Path) -> str:
    """Fingerprint composition HTML/CSS/JS so edits invalidate the generated root."""
    folder = workspace / "compositions"
    digest = hashlib.sha256()
    if not folder.is_dir():
        return digest.hexdigest()
    for candidate in sorted(folder.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if candidate.is_symlink() or not candidate.is_file() or candidate.suffix.casefold() not in {".html", ".css", ".js"}:
            continue
        try:
            relative = candidate.relative_to(folder).as_posix()
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            with candidate.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0")
        except (OSError, ValueError):
            return ""
    return digest.hexdigest()


def _ensure_gsap_loader(source: str, required: bool) -> str:
    """Load GSAP from the root document before any nested composition scripts run."""
    if not required or _has_gsap_loader(source):
        return source
    head_end = re.search(r"</head\s*>", source, re.I)
    if head_end is None:
        raise HyperFramesSyncError("Cannot add the required GSAP runtime: generated composition has no closing head tag.")
    tag = f'<script src="{GSAP_RUNTIME_URL}"></script>\n'
    return source[:head_end.start()] + tag + source[head_end.start():]


def _nested_mount_source(workspace: Path, value: str) -> Path | None:
    """Resolve only a direct compositions/<file>.html reference inside the workspace."""
    normalized = str(value or "").replace("\\", "/")
    parts = normalized.split("/")
    if len(parts) != 2 or parts[0] != "compositions" or not parts[1].lower().endswith(".html"):
        return None
    if any(part in {"", ".", ".."} for part in parts):
        return None
    folder = (workspace / "compositions").resolve()
    candidate = (workspace / Path(*parts)).resolve()
    try:
        candidate.relative_to(folder)
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def _existing_nested_composition_hosts(workspace: Path) -> dict[str, str]:
    """Read valid existing mount tags so a native timeline resync cannot erase them."""
    index_path = workspace / "index.html"
    try:
        index = index_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    discovered = _discover_nested_compositions(workspace)
    hosts: dict[str, str] = {}
    pattern = r"<div\b[^>]*\bdata-composition-src\s*=\s*([\"'])([^\"']+)\1[^>]*>\s*</div>"
    for match in re.finditer(pattern, index, re.I | re.S):
        tag = match.group(0)
        classes = re.search(r"\bclass\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
        declared_id = re.search(r"\bdata-composition-id\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
        if not classes or "clip" not in classes.group(2).split() or not declared_id:
            continue
        composition_id = declared_id.group(2)
        source = _nested_mount_source(workspace, match.group(2))
        expected = discovered.get(composition_id)
        if source is not None and expected is not None and source == expected.resolve():
            if not re.search(r"(?<![\w:-])id\s*=", tag, re.I):
                tag = re.sub(
                    r"^<div\b",
                    f'<div id="composition-{html.escape(composition_id, quote=True)}"',
                    tag, count=1, flags=re.I,
                )
            hosts.setdefault(composition_id, tag)
    return hosts


def _nested_composition_duration(path: Path, fallback: float) -> float:
    """Infer a restored host's duration from its internal timed clips when possible."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return max(0.001, fallback)
    template = re.search(r"<template\b[^>]*>(.*?)</template\s*>", source, re.I | re.S)
    if template is None:
        return max(0.001, fallback)
    latest_end = 0.0
    for tag_match in re.finditer(r"<[^>]+>", template.group(1), re.I | re.S):
        tag = tag_match.group(0)
        start_match = re.search(r"\bdata-start\s*=\s*([\"'])([0-9.]+)\1", tag, re.I)
        duration_match = re.search(r"\bdata-duration\s*=\s*([\"'])([0-9.]+)\1", tag, re.I)
        if not start_match or not duration_match:
            continue
        try:
            start = float(start_match.group(2))
            duration = float(duration_match.group(2))
        except (TypeError, ValueError):
            continue
        if 0 <= start < 86400 and 0 < duration < 86400:
            latest_end = max(latest_end, start + duration)
    return max(0.001, latest_end or fallback)


def _nested_compositions_are_mounted(workspace: Path) -> bool:
    """A sync is stale when a valid custom composition exists but has no root mount."""
    discovered = _discover_nested_compositions(workspace)
    if not discovered:
        return True
    mounted = _existing_nested_composition_hosts(workspace)
    return set(discovered).issubset(mounted)


def _nested_composition_mounts(workspace: Path, timeline: TimelineDocument,
                               duration: float, width: int, height: int) -> list[str]:
    """Preserve valid mounts and automatically mount any saved composition that lacks one."""
    discovered = _discover_nested_compositions(workspace)
    if not discovered:
        return []
    existing = _existing_nested_composition_hosts(workspace)
    track_index = len(timeline.tracks)
    mounts: list[str] = []
    for composition_id, source in discovered.items():
        if composition_id in existing:
            mounts.append(existing[composition_id])
            continue
        nested_duration = _nested_composition_duration(source, duration)
        mounts.append(
            f'<div id="composition-{html.escape(composition_id, quote=True)}" class="clip" '
            f'data-composition-id="{html.escape(composition_id, quote=True)}" '
            f'data-composition-src="compositions/{html.escape(source.name, quote=True)}" '
            f'data-start="0.000000" data-duration="{nested_duration:.6f}" '
            f'data-track-index="{track_index}" data-width="{width}" data-height="{height}"></div>'
        )
    return mounts


def is_current_sync(workspace: str | Path, project_document: dict[str, Any]) -> bool:
    """Return true only when project data, composition and every media byte are current."""
    workspace_root = Path(workspace).expanduser().resolve()
    manifest_path = workspace_root / "hyperfame-sync.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return False
        composition = str(manifest.get("composition") or "")
        composition_path = Path(composition)
        if composition_path.is_absolute():
            return False
        (workspace_root / composition_path).resolve().relative_to(workspace_root)
        if not (workspace_root / composition_path).is_file():
            return False
        composition_source = (workspace_root / composition_path).read_text(encoding="utf-8")
        needs_gsap = _nested_compositions_require_gsap(workspace_root)
        assets = manifest.get("assets", [])
        project_assets = project_document.get("assets", [])
        if not isinstance(assets, list) or not isinstance(project_assets, list):
            return False
        timeline = TimelineDocument.from_dict(project_document.get("timeline", {}))
        referenced_ids = {
            clip.asset_id for clip in timeline.clips
            if clip.kind != "text" and not (clip.kind == "overlay" and "text" in clip.properties)
        }
        project_asset_map = {
            str(item.get("asset_id")): item for item in project_assets
            if isinstance(item, dict) and item.get("asset_id")
        }
        manifest_asset_map = {
            str(item.get("asset_id")): item for item in assets
            if isinstance(item, dict) and item.get("asset_id")
        }
        if not referenced_ids.issubset(project_asset_map) or set(manifest_asset_map) != referenced_ids:
            return False
        project_root = workspace_root.parent.parent
        for asset_id in referenced_ids:
            item = manifest_asset_map[asset_id]
            expected_source = _asset_source(project_asset_map[asset_id], project_root)
            if Path(str(item.get("source") or "")).expanduser().resolve() != expected_source.resolve():
                return False
            if not _manifest_asset_is_current(workspace_root, item):
                return False
        return (
            manifest.get("schema_version") == SYNC_SCHEMA_VERSION
            and manifest.get("native_project_sha256") == _project_fingerprint(project_document)
            and manifest.get("nested_compositions_sha256") == _nested_compositions_fingerprint(workspace_root)
            and (not needs_gsap or _has_gsap_loader(composition_source))
            and _nested_compositions_are_mounted(workspace_root)
            and _ensure_stable_composition_ids(composition_source, "hyperfame") == composition_source
            and not _nested_compositions_need_normalization(workspace_root)
        )
    except (HyperFramesSyncError, OSError, ValueError, TypeError, KeyError):
        return False

def _safe_filename(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return name or "media"


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(value, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _asset_source(asset: dict[str, Any], project_root: Path) -> Path:
    raw = str(asset.get("path") or "").strip()
    source = Path(raw).expanduser() if raw else Path()
    if raw and source.is_file():
        return source.resolve()
    relative = str(asset.get("relative_path") or "").strip()
    if relative:
        candidate = (project_root / relative).resolve()
        if candidate.is_file():
            return candidate
    raise HyperFramesSyncError(
        f"Media source is unavailable for asset {asset.get('asset_id') or asset.get('filename')!r}. "
        "Rescan the media folder and update the native project."
    )


def _file_sha256(path: Path) -> str:
    """Hash a file in bounded chunks so media verification does not load it into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_asset_is_current(workspace: Path, item: dict[str, Any]) -> bool:
    """Verify both the original source and staged render copy against the saved digest."""
    try:
        expected = str(item["sha256"])
        if len(expected) != 64:
            return False
        source = Path(str(item["source"])).expanduser()
        relative = Path(str(item["render_path"]))
        if relative.is_absolute():
            return False
        workspace_root = workspace.resolve()
        staged = (workspace_root / relative).resolve()
        staged.relative_to(workspace_root)
        return (
            source.is_file()
            and staged.is_file()
            and _file_sha256(source) == expected
            and _file_sha256(staged) == expected
        )
    except (KeyError, OSError, TypeError, ValueError):
        return False


def _copy_asset(asset: dict[str, Any], project_root: Path, assets_dir: Path) -> tuple[str, bool, str]:
    source = _asset_source(asset, project_root)
    asset_id = str(asset.get("asset_id") or "")
    identity = asset_id[:12] if asset_id else hashlib.sha1(str(source).encode()).hexdigest()[:12]
    target_name = f"{identity}-{_safe_filename(source.name)}"
    target = assets_dir / target_name
    source_digest = _file_sha256(source)
    copied = False
    if not target.is_file() or _file_sha256(target) != source_digest:
        temporary = target.with_name(target.name + ".copying")
        try:
            shutil.copy2(source, temporary)
            if _file_sha256(temporary) != source_digest:
                raise HyperFramesSyncError(
                    f"Media source changed while it was being staged: {source}. Retry synchronization."
                )
            os.replace(temporary, target)
            copied = True
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise HyperFramesSyncError(f"Unable to stage media asset {source}: {exc}") from exc
        except HyperFramesSyncError:
            temporary.unlink(missing_ok=True)
            raise
    return f"assets/{target_name}", copied, source_digest


def _clip_motion_rows(clip: Any) -> dict[str, list[dict[str, Any]]]:
    """Read renderer-neutral keyframes and native Concat bulk-animation rows."""
    properties = clip.properties if isinstance(clip.properties, dict) else {}
    raw = properties.get("keyframes")
    if not raw:
        native = properties.get("concat_native_clip", {})
        raw = native.get("keys") if isinstance(native, dict) else None
    aliases = {
        "scale": ("scale_x", "scale_y"),
        "scaleX": ("scale_x",),
        "scaleY": ("scale_y",),
        "offsetX": ("position_x",),
        "offsetY": ("position_y",),
        "x": ("position_x",),
        "y": ("position_y",),
        "scale_x": ("scale_x",),
        "scale_y": ("scale_y",),
        "position_x": ("position_x",),
        "position_y": ("position_y",),
        "rotation": ("rotation",),
        "opacity": ("opacity",),
    }
    ease_map = {
        (0.0, 0.0, 1.0, 1.0): "linear",
        (0.42, 0.0, 1.0, 1.0): "ease-in",
        (0.0, 0.0, 0.58, 1.0): "ease-out",
        (0.42, 0.0, 0.58, 1.0): "ease-in-out",
    }
    rows: list[tuple[str | None, Any]] = []
    if isinstance(raw, dict):
        for property_name, values in raw.items():
            if isinstance(values, list):
                rows.extend((str(property_name), item) for item in values)
    elif isinstance(raw, list):
        rows.extend((None, item) for item in raw)
    result: dict[str, list[dict[str, Any]]] = {}
    duration = max(float(clip.duration), 1e-9)
    for mapped_property, item in rows:
        if not isinstance(item, dict):
            continue
        property_name = str(item.get("property") or mapped_property or "")
        targets = aliases.get(property_name, ())
        if not targets:
            continue
        try:
            at = float(item["at"]) if "at" in item else float(item["time"]) / duration
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0.0 <= at <= 1.0 and abs(value) < float("inf")):
            continue
        interpolation = item.get("interpolation")
        if interpolation not in {"linear", "hold", "ease-in", "ease-out", "ease-in-out"}:
            try:
                ease = tuple(round(float(part), 6) for part in item.get("ease", []))
            except (TypeError, ValueError):
                ease = ()
            interpolation = ease_map.get(ease, "linear")
        for target in targets:
            result.setdefault(target, []).append({
                "at": at, "value": value, "interpolation": interpolation,
            })
    for values in result.values():
        values.sort(key=lambda row: row["at"])
    return result


def _motion_value(rows: list[dict[str, Any]], at: float, default: float) -> float:
    if not rows:
        return default
    if at <= rows[0]["at"]:
        return float(rows[0]["value"])
    if at >= rows[-1]["at"]:
        return float(rows[-1]["value"])
    for left, right in zip(rows, rows[1:]):
        if left["at"] <= at <= right["at"]:
            if left["interpolation"] == "hold":
                return float(left["value"])
            span = right["at"] - left["at"]
            progress = (at - left["at"]) / span if span > 0 else 1.0
            ease = left["interpolation"]
            if ease == "ease-in":
                progress = progress * progress
            elif ease == "ease-out":
                progress = 1.0 - (1.0 - progress) ** 2
            elif ease == "ease-in-out":
                progress = progress * progress * (3.0 - 2.0 * progress)
            return float(left["value"]) + (float(right["value"]) - float(left["value"])) * progress
    return float(rows[-1]["value"])


def _motion_timing(rows: dict[str, list[dict[str, Any]]], at: float) -> str:
    for values in rows.values():
        for left, right in zip(values, values[1:]):
            if left["at"] <= at < right["at"]:
                return {
                    "linear": "linear",
                    "hold": "steps(1,end)",
                    "ease-in": "cubic-bezier(0.42,0,1,1)",
                    "ease-out": "cubic-bezier(0,0,0.58,1)",
                    "ease-in-out": "cubic-bezier(0.42,0,0.58,1)",
                }[left["interpolation"]]
    return "linear"


def _clip_motion_css(clip: Any) -> tuple[str, str]:
    """Compile each native transform property to its own interpolated CSS animation.

    CSS timing functions apply to a whole animated property, not independently
    to components of a combined transform(). Registered custom properties keep
    scale, position and rotation easing independent when their keyframes differ.
    """
    if clip.kind not in {"image", "video"}:
        return "", ""
    rows = _clip_motion_rows(clip)
    transform_keys = ("scale_x", "scale_y", "position_x", "position_y", "rotation")
    transform_rows = {key: rows[key] for key in transform_keys if rows.get(key)}
    opacity_rows = rows.get("opacity", [])
    if not transform_rows and not opacity_rows:
        return "", ""

    properties = clip.properties if isinstance(clip.properties, dict) else {}
    transform = properties.get("transform", {})
    if not isinstance(transform, dict):
        transform = {}
    native = properties.get("concat_native_clip", {})
    if not isinstance(native, dict):
        native = {}
    base = {
        "scale_x": float(properties.get("scaleX", properties.get("scale", transform.get("scale", native.get("scale", 1.0))))),
        "scale_y": float(properties.get("scaleY", properties.get("scale", transform.get("scale", native.get("scale", 1.0))))),
        "position_x": float(properties.get("offsetX", transform.get("x", native.get("offsetX", 0.0)))),
        "position_y": float(properties.get("offsetY", transform.get("y", native.get("offsetY", 0.0)))),
        "rotation": float(properties.get("rotation", transform.get("rotation", native.get("rotation", 0.0)))),
    }
    identity = hashlib.sha1(str(clip.clip_id).encode("utf-8")).hexdigest()[:12]
    css: list[str] = []
    animation_names: list[str] = []
    animation_durations: list[str] = []
    animation_timings: list[str] = []
    animation_fills: list[str] = []
    animation_iterations: list[str] = []
    inline_parts: list[str] = []

    if transform_rows:
        custom_names = {
            "scale_x": f"--hf-{identity}-scale-x",
            "scale_y": f"--hf-{identity}-scale-y",
            "position_x": f"--hf-{identity}-position-x",
            "position_y": f"--hf-{identity}-position-y",
            "rotation": f"--hf-{identity}-rotation",
        }
        syntax = {
            "scale_x": ("<number>", f"{base['scale_x']:.6f}"),
            "scale_y": ("<number>", f"{base['scale_y']:.6f}"),
            "position_x": ("<percentage>", f"{base['position_x'] * 100:.6f}%"),
            "position_y": ("<percentage>", f"{base['position_y'] * 100:.6f}%"),
            "rotation": ("<angle>", f"{base['rotation']:.6f}deg"),
        }
        for key, custom_name in custom_names.items():
            css_syntax, initial = syntax[key]
            css.append(
                f'@property {custom_name}{{syntax:"{css_syntax}";inherits:false;initial-value:{initial};}}'
            )
            inline_parts.append(f"{custom_name}:{initial};")
            if key not in transform_rows:
                continue
            values = transform_rows[key]
            name = f"hf-motion-{identity}-{key.replace('_', '-')}"
            declarations = []
            for index, row in enumerate(values):
                at = float(row["at"])
                value = float(row["value"])
                if key in {"position_x", "position_y"}:
                    rendered = f"{value * 100:.6f}%"
                elif key == "rotation":
                    rendered = f"{value:.6f}deg"
                else:
                    rendered = f"{value:.6f}"
                timing = _motion_timing({key: values}, at)
                declarations.append(
                    f"{at * 100:.6f}%{{{custom_name}:{rendered};animation-timing-function:{timing};}}"
                )
            if len(values) == 1:
                row = values[0]
                at = float(row["at"])
                value = float(row["value"])
                rendered = (f"{value * 100:.6f}%" if key in {"position_x", "position_y"}
                            else f"{value:.6f}deg" if key == "rotation" else f"{value:.6f}")
                declarations.append(f"100%{{{custom_name}:{rendered};}}")
            css.append(f"@keyframes {name}{{{''.join(declarations)}}}")
            animation_names.append(name)
            animation_durations.append(f"{float(clip.duration):.6f}s")
            animation_timings.append("linear")
            animation_fills.append("both")
            animation_iterations.append("1")

        inline_parts.append(
            "transform:translate("
            f"var({custom_names['position_x']}),var({custom_names['position_y']})) "
            f"scale(var({custom_names['scale_x']}),var({custom_names['scale_y']})) "
            f"rotate(var({custom_names['rotation']}));"
        )

    if opacity_rows:
        name = f"hf-motion-{identity}-opacity"
        declarations = []
        for row in opacity_rows:
            at = float(row["at"])
            value = max(0.0, min(1.0, float(row["value"])))
            timing = _motion_timing({"opacity": opacity_rows}, at)
            declarations.append(
                f"{at * 100:.6f}%{{opacity:{value:.6f};animation-timing-function:{timing};}}"
            )
        if len(opacity_rows) == 1:
            row = opacity_rows[0]
            declarations.append(
                f"100%{{opacity:{max(0.0, min(1.0, float(row['value']))):.6f};}}"
            )
        css.append(f"@keyframes {name}{{{''.join(declarations)}}}")
        animation_names.append(name)
        animation_durations.append(f"{float(clip.duration):.6f}s")
        animation_timings.append("linear")
        animation_fills.append("both")
        animation_iterations.append("1")

    inline_parts.extend([
        f"animation-name:{','.join(animation_names)};",
        f"animation-duration:{','.join(animation_durations)};",
        f"animation-timing-function:{','.join(animation_timings)};",
        f"animation-fill-mode:{','.join(animation_fills)};",
        f"animation-iteration-count:{','.join(animation_iterations)};",
    ])
    return "".join(css), "".join(inline_parts)

def _clip_markup(clip: Any, track_index: int, track: Any, asset_map: dict[str, dict[str, Any]],
                 copied_paths: dict[str, str], motion_style: str = "") -> str:
    native_clip_id = str(clip.clip_id)
    dom_clip_id = "clip-" + (re.sub(r"[^A-Za-z0-9_-]+", "-", native_clip_id).strip("-") or "item")
    common = (
        f'id="{html.escape(dom_clip_id, quote=True)}" '
        f'data-native-clip-id="{html.escape(native_clip_id, quote=True)}" '
        f'data-start="{clip.start:.6f}" data-duration="{clip.duration:.6f}" '
        f'data-track-index="{track_index}"'
    )
    style = f"z-index:{track_index};opacity:{clip.opacity:.4f};{motion_style}"
    if clip.kind == "text" or (clip.kind == "overlay" and "text" in clip.properties):
        text_value = str(clip.properties.get("text") or clip.label or "")
        text_style = style + "display:flex;align-items:center;justify-content:center;"
        font_size = clip.properties.get("font_size")
        if isinstance(font_size, (int, float)) and 8 <= float(font_size) <= 300:
            text_style += f"font-size:{float(font_size):.1f}px;"
        color = str(clip.properties.get("color") or "#ffffff")
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            text_style += f"color:{color};"
        return (
            f'<div class="clip" {common} style="{text_style}">'
            f'{html.escape(text_value)}</div>'
        )

    asset = asset_map.get(clip.asset_id)
    if asset is None:
        raise HyperFramesSyncError(
            f"Timeline clip {clip.clip_id} references missing asset {clip.asset_id}."
        )
    src = copied_paths.get(clip.asset_id)
    if not src:
        raise HyperFramesSyncError(f"No staged media path for asset {clip.asset_id}.")
    safe_src = html.escape(src, quote=True)
    common += f' data-media-start="{clip.source_in:.6f}"'
    common += f' data-playback-rate="{clip.playback_rate:.6f}"'
    common += f' data-volume="{clip.volume:.4f}"'
    if clip.kind == "image" or asset.get("media_type") == "image":
        return (
            f'<img class="clip" {common} src="{safe_src}" '
            f'alt="{html.escape(clip.label or asset.get("filename") or "Image", quote=True)}" '
            f'style="{style}object-fit:cover;" />'
        )
    if clip.kind == "audio" or asset.get("media_type") == "audio":
        muted = " muted" if track.muted or clip.volume == 0 else ""
        return f'<audio {common} src="{safe_src}"{muted}></audio>'
    if clip.kind == "video" or asset.get("media_type") == "video":
        has_audio = bool(asset.get("has_audio")) and not track.muted and clip.volume > 0
        audio_attribute = ' data-has-audio="true"' if has_audio else " muted"
        return (
            f'<video {common} src="{safe_src}" playsinline preload="auto"'
            f'{audio_attribute} style="{style}object-fit:cover;"></video>'
        )
    raise HyperFramesSyncError(
        f"Unsupported HyperFrames media kind {clip.kind!r} on clip {clip.clip_id}."
    )


def _composition_html(project: dict[str, Any], timeline: TimelineDocument,
                      asset_map: dict[str, dict[str, Any]], copied_paths: dict[str, str],
                      nested_mounts: list[str] | None = None) -> str:
    settings = project.get("settings", {})
    width = int(settings.get("width", 1920))
    height = int(settings.get("height", 1080))
    fps = float(settings.get("fps", timeline.fps))
    duration = max(timeline.duration, max((clip.end for clip in timeline.clips), default=0.0))
    track_indexes = {track.track_id: index for index, track in enumerate(
        sorted(timeline.tracks, key=lambda item: (item.order, item.track_id))
    )}
    tracks = {track.track_id: track for track in timeline.tracks}
    body = []
    motion_styles = []
    for clip in sorted(timeline.clips, key=lambda item: (item.start, track_indexes[item.track_id])):
        track = tracks[clip.track_id]
        if not track.visible:
            continue
        motion_css, motion_style = _clip_motion_css(clip)
        if motion_css:
            motion_styles.append(motion_css)
        body.append(_clip_markup(
            clip, track_indexes[clip.track_id], track, asset_map, copied_paths, motion_style
        ))
    title = html.escape(str(project.get("title") or "HyperFame Project"))
    composition_id = "hyperfame-" + str(project.get("project_id") or "project")[:12]
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    html, body {{ margin: 0; width: 100%; height: 100%; overflow: hidden; background: #000; }}
    #main {{ position: relative; width: 100%; height: 100%; overflow: hidden; background: #000; }}
    .clip {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
    img.clip, video.clip {{ object-fit: cover; }}
    audio {{ display: none; }}
    {"".join(motion_styles)}
  </style>
</head>
<body>
  <div id="main" data-composition-id="{html.escape(composition_id, quote=True)}"
       data-start="0" data-duration="{duration:.6f}" data-width="{width}"
       data-height="{height}" data-fps="{fps:.6f}" data-no-timeline>
    {"".join(body)}
  </div>
    {"".join(nested_mounts or [])}
</body>
</html>
"""


def sync_project(project_root: str | Path, project_document: dict[str, Any]) -> HyperFramesSyncResult:
    """Generate an editable HyperFrames HTML composition from the native timeline.

    Source media is copied into a private engine workspace; originals and the
    renderer-neutral native timeline are never rewritten by this conversion.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise HyperFramesSyncError(f"Native project folder does not exist: {root}")
    timeline = TimelineDocument.from_dict(project_document.get("timeline", {}))
    assets = project_document.get("assets", [])
    if not isinstance(assets, list):
        raise HyperFramesSyncError("Native project assets must be a list.")
    asset_map = {
        str(item.get("asset_id")): item
        for item in assets if isinstance(item, dict) and item.get("asset_id")
    }
    workspace = root / WORKSPACE_DIRECTORY
    try:
        workspace.resolve().relative_to(root)
    except (OSError, ValueError) as exc:
        raise HyperFramesSyncError("HyperFrames workspace must remain inside the active project folder.") from exc
    assets_dir = workspace / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    try:
        assets_dir.resolve().relative_to(workspace.resolve())
    except (OSError, ValueError) as exc:
        raise HyperFramesSyncError("HyperFrames asset workspace must remain inside its project workspace.") from exc

    referenced_ids = {
        clip.asset_id for clip in timeline.clips
        if clip.kind != "text" and not (clip.kind == "overlay" and "text" in clip.properties)
    }
    copied_paths: dict[str, str] = {}
    copied_count = 0
    manifest_assets = []
    for asset_id in sorted(referenced_ids):
        asset = asset_map.get(asset_id)
        if asset is None:
            raise HyperFramesSyncError(f"Timeline references unknown media asset: {asset_id}")
        relative_path, copied, asset_sha256 = _copy_asset(asset, root, assets_dir)
        copied_paths[asset_id] = relative_path
        copied_count += int(copied)
        source = _asset_source(asset, root)
        manifest_assets.append({
            "asset_id": asset_id,
            "source": str(source),
            "render_path": relative_path,
            "size_bytes": source.stat().st_size,
            "modified_ns": source.stat().st_mtime_ns,
            "sha256": asset_sha256,
        })

    settings = project_document.get("settings", {})
    width = int(settings.get("width", 1920))
    height = int(settings.get("height", 1080))
    timeline_duration = max(timeline.duration, max((clip.end for clip in timeline.clips), default=0.0))
    # Upgrade existing custom intro/title compositions before rebuilding the root
    # document so legacy linked CSS, Impact font declarations and missing edit IDs
    # are repaired automatically on the next preview, check or render.
    _normalize_nested_compositions(workspace)
    nested_mounts = _nested_composition_mounts(
        workspace, timeline, timeline_duration, width, height
    )
    nested_gsap_required = _nested_compositions_require_gsap(workspace)
    nested_compositions_sha256 = _nested_compositions_fingerprint(workspace)
    composition = _composition_html(
        project_document, timeline, asset_map, copied_paths, nested_mounts
    )
    # Normalize every timeline-visible root element, including legacy nested
    # composition hosts created before stable IDs were required by Studio.
    composition = _ensure_stable_composition_ids(composition, "hyperfame")
    composition = _ensure_gsap_loader(composition, nested_gsap_required)
    composition_file = workspace / "index.html"
    manifest_file = workspace / "hyperfame-sync.json"
    _atomic_text(composition_file, composition)
    manifest = {
        "schema_version": SYNC_SCHEMA_VERSION,
        "project_id": project_document.get("project_id"),
        "upstream": "https://github.com/heygen-com/hyperframes",
        "upstream_revision": PINNED_UPSTREAM_REVISION,
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "native_timeline_version": timeline.version,
        "native_project_sha256": _project_fingerprint(project_document),
        "nested_compositions_sha256": nested_compositions_sha256,
        "timeline_fps": timeline.fps,
        "timeline_duration": timeline.duration,
        "composition": "index.html",
        "assets": manifest_assets,
    }
    _atomic_text(manifest_file, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    metadata = project_document.setdefault("metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
        project_document["metadata"] = metadata
    metadata["hyperframes"] = {
        "workspace": WORKSPACE_DIRECTORY.as_posix(),
        "composition": (WORKSPACE_DIRECTORY / "index.html").as_posix(),
        "manifest": (WORKSPACE_DIRECTORY / "hyperfame-sync.json").as_posix(),
        "upstream_revision": PINNED_UPSTREAM_REVISION,
        "synced_at": manifest["synced_at"],
    }
    save_project(root, project_document)
    return HyperFramesSyncResult(
        workspace=workspace,
        composition_file=composition_file,
        manifest_file=manifest_file,
        copied_assets=copied_count,
        clip_count=len(timeline.clips),
    )
