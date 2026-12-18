"""Read-only inventory of the pinned Scene Builder asset source.

The Windows installer provisions a pinned source cache. Legacy developer checkouts
may still provide Source/Scene-Builder. This module
uses its audited catalogues and license notices; it never fetches a remote
asset shelf and never imports unrelated UI images as creative assets.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from functools import lru_cache
import re
import subprocess
from pathlib import Path
from typing import Any


SOURCE_REPOSITORY = "https://github.com/dilshadshahsyed883-cmd/scenebuilder"
SOURCE_REVISION = "8413f34e3ebbef8547272a23502c1998f0dc4995"
COLOR_GRADING_PRESET_NAMES = (
    ("hyperfame.color-grade.cinematic", "Cinematic"),
    ("hyperfame.color-grade.sports-vibrant", "Sports Vibrant"),
    ("hyperfame.color-grade.dark-documentary", "Dark Documentary"),
    ("hyperfame.color-grade.natural-hd", "Natural HD"),
)


class AssetSourceUnavailable(RuntimeError):
    """Raised when the pinned Scene Builder source submodule is not initialized."""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[6]


def managed_source_root() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "HyperFame" / "runtime" / "creative-assets" / SOURCE_REVISION if local else None


def source_root() -> Path:
    managed = managed_source_root()
    root = managed if managed is not None and managed.is_dir() else repository_root() / "Source" / "Scene-Builder"
    required = (
        root / "upstream/src/crates/concat-api/src/sfx_catalogue.rs",
        root / "upstream/src/crates/concat-project/overlay-assets/catalog.json",
        root / "cloud_render/scenebuilder/hybrid/looks_catalogue.json",
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise AssetSourceUnavailable(
            "Creative Assets source is unavailable. Run the HyperFame installer to provision the pinned source cache "
            "(legacy: Source/Scene-Builder). Missing: " + ", ".join(missing)
        )
    return root


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AssetSourceUnavailable(f"Unable to read source catalogue {path}: {exc}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_revision(root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        value = result.stdout.strip()
        return value if result.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", value) else None
    except (OSError, subprocess.SubprocessError):
        return None


def _rust_sound_rows(root: Path) -> list[dict[str, Any]]:
    source = (root / "upstream/src/crates/concat-api/src/sfx_catalogue.rs").read_text(encoding="utf-8")
    manifest_path = root / "upstream/src/crates/concat-api/src/sfx_assets/manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise AssetSourceUnavailable("The upstream sound-effect manifest is missing or unsafe.")
    manifest = _read_json(manifest_path)
    if not isinstance(manifest, list) or len(manifest) != 50:
        raise AssetSourceUnavailable("Expected 50 bundled WAV source/license records.")
    by_id = {row.get("id"): row for row in manifest if isinstance(row, dict)}
    license_path = root / "upstream/src/crates/concat-api/src/sfx_assets/UPSTREAM-LICENSES.md"
    if license_path.is_symlink() or not license_path.is_file():
        raise AssetSourceUnavailable("The upstream sound-effect license notices are missing.")
    rows: list[dict[str, Any]] = []
    header = re.compile(
        r'Sound\{id:"([^"]+)",name:"([^"]+)",category:"([^"]+)",'
        r'ms:(\d+),gain:([0-9.]+),voice:Voice::'
    )
    for match in header.finditer(source):
        ident, name, category, duration, gain = match.groups()
        end = source.find("},", match.end())
        tail = source[match.end():end if end >= 0 else len(source)]
        wav_match = re.search(r'include_bytes!\("sfx_assets/([^"]+)"\)', tail)
        url_match = re.search(r'include_bytes!\("sfx_assets/[^"]+"\),\s*"([^"]+)"', tail)
        bundled = wav_match is not None
        record: dict[str, Any] = {
            "id": ident,
            "name": name,
            "category": category,
            "duration_seconds": int(duration) / 1000.0,
            "duration_ms": int(duration),
            "default_gain": float(gain),
            "kind": "bundled" if bundled else "synthesized",
            "license": "CC0-1.0",
            "license_file": "upstream/src/crates/concat-api/src/sfx_assets/UPSTREAM-LICENSES.md",
            "source_path": (
                "upstream/src/crates/concat-api/src/sfx_assets/" + wav_match.group(1)
                if bundled else "Original deterministic Scene Builder synthesis"
            ),
            "wav_file": wav_match.group(1) if bundled else None,
            "source_url": url_match.group(1) if url_match else None,
        }
        source_row = by_id.get(ident, {})
        if source_row:
            record["source_sha256"] = source_row.get("sha256")
            record["wav_sha256"] = source_row.get("wav_sha256")
            record["source_license"] = source_row.get("license")
            if bundled and source_row.get("wav"):
                record["source_path"] = "upstream/src/crates/concat-api/src/sfx_assets/" + str(source_row["wav"])
        if bundled:
            wav_path = root / record["source_path"]
            if wav_path.is_symlink() or not wav_path.is_file():
                raise AssetSourceUnavailable(f"Bundled SFX WAV is missing or unsafe: {record['source_path']}")
            expected_hash = record.get("wav_sha256")
            if not isinstance(expected_hash, str) or _sha256(wav_path).casefold() != expected_hash.casefold():
                raise AssetSourceUnavailable(f"Bundled SFX WAV hash mismatch: {ident}")
        rows.append(record)
    if len(rows) != 56:
        raise AssetSourceUnavailable(f"Expected 56 built-in sound entries; found {len(rows)}.")
    if sum(item["kind"] == "bundled" for item in rows) != 50 or sum(item["kind"] == "synthesized" for item in rows) != 6:
        raise AssetSourceUnavailable("Expected 50 bundled WAV sounds and 6 deterministic synthesized sounds.")
    return rows


def _font_catalogue(root: Path) -> tuple[list[dict[str, Any]], dict[str, str], str]:
    resolver = root / "cloud_render/scenebuilder/hybrid/fonts.py"
    tree = ast.parse(resolver.read_text(encoding="utf-8"))
    assignments: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"FACES", "ITALIC_FACES", "ALIASES", "DEFAULT_FAMILY"}:
                    assignments[target.id] = ast.literal_eval(node.value)
    faces = assignments.get("FACES", {})
    italics = assignments.get("ITALIC_FACES", {})
    aliases = assignments.get("ALIASES", {})
    default_family = assignments.get("DEFAULT_FAMILY", "Hanken Grotesk")
    if (not isinstance(faces, dict) or not isinstance(italics, dict)
            or not isinstance(aliases, dict) or not isinstance(default_family, str)):
        raise AssetSourceUnavailable("The upstream bundled-font map is malformed.")
    font_root = root / "upstream/src/crates/concat-text/fonts"
    rows = []
    for family, weights in faces.items():
        regular_variants = dict(weights)
        italic_variants = dict(italics.get(family, {}))
        files = sorted(set(regular_variants.values()) | set(italic_variants.values()))
        for filename in files:
            face_path = font_root / filename
            if face_path.is_symlink() or not face_path.is_file():
                raise AssetSourceUnavailable(f"Bundled font file is missing or unsafe: {filename}")
        token = re.sub(r"[^A-Za-z0-9]", "", family)
        if family == "Noto Sans CJK SC":
            token = "NotoSansCJK"
        license_name = f"LICENSE-{token}.txt"
        license_path = font_root / license_name
        if license_path.is_symlink() or not license_path.is_file():
            raise AssetSourceUnavailable(f"Bundled font license notice is missing: {license_name}")
        rows.append({
            "id": "font." + re.sub(r"[^a-z0-9]+", "-", family.casefold()).strip("-"),
            "family": family,
            "files": [
                {
                    "file": filename,
                    "path": f"upstream/src/crates/concat-text/fonts/{filename}",
                    "weight": next(
                        (int(w) for w, name in regular_variants.items() if name == filename),
                        next((int(w) for w, name in italic_variants.items() if name == filename), 400),
                    ),
                    "italic": filename in set(italic_variants.values()),
                }
                for filename in files
            ],
            "license": license_name,
            "license_path": f"upstream/src/crates/concat-text/fonts/{license_name}",
            "license_available": license_path.is_file(),
            "gpu_portable": True,
        })
    rows.sort(key=lambda row: row["family"].casefold())
    file_count = sum(len(row["files"]) for row in rows)
    if len(rows) != 37 or file_count != 52:
        raise AssetSourceUnavailable(
            f"Bundled font audit changed: expected 37 families/52 files, found {len(rows)}/{file_count}."
        )
    return rows, aliases, default_family


def _font_fallback_families(root: Path, default_family: str) -> list[str]:
    source = root / "cloud_render/scenebuilder/hybrid/font_layout.py"
    if not source.is_file():
        raise AssetSourceUnavailable("The upstream script-fallback font layout is missing.")
    text = source.read_text(encoding="utf-8")
    match = re.search(r"SCRIPT_FAMILIES\s*=\s*\((.*?)\)", text, re.S)
    if not match:
        raise AssetSourceUnavailable("The upstream script-fallback family list is malformed.")
    script_families = re.findall(r'"([^"]+)"', match.group(1))
    if len(script_families) != 6:
        raise AssetSourceUnavailable("Expected six upstream Noto script fallback families.")
    ordered = ["Inter", default_family, *script_families]
    return list(dict.fromkeys(ordered))


def _preset_metadata(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8-sig")
    ident = re.search(r'(?m)^id\s*=\s*"([^"]+)"', raw)
    name = re.search(r'(?m)^name\s*=\s*"([^"]+)"', raw)
    return {
        "id": ident.group(1) if ident else path.parent.name,
        "name": name.group(1) if name else path.parent.name.replace("-", " ").title(),
        "raw": raw,
    }


def _text_presets(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    base = root / "upstream/src/crates/concat/text-presets"
    general: list[dict[str, Any]] = []
    captions: list[dict[str, Any]] = []
    for path in sorted(base.rglob("*.toml")):
        item = _preset_metadata(path)
        relative = path.relative_to(base)
        item["source_path"] = f"upstream/src/crates/concat/text-presets/{relative.as_posix()}"
        if relative.parts and relative.parts[0].startswith("cuda-"):
            captions.append(item)
        else:
            general.append(item)
    if len(general) + len(captions) != 41 or len(captions) != 9:
        raise AssetSourceUnavailable(
            f"Text preset audit changed: expected 41 total/9 GPU captions, "
            f"found {len(general) + len(captions)}/{len(captions)}."
        )
    return general, captions


def _looks(root: Path) -> list[dict[str, Any]]:
    raw = _read_json(root / "cloud_render/scenebuilder/hybrid/looks_catalogue.json")
    if isinstance(raw, dict):
        rows = raw.get("looks", raw.get("presets", []))
    else:
        rows = raw
    if not isinstance(rows, list) or len(rows) != 21:
        raise AssetSourceUnavailable("Expected 21 upstream hybrid colour-look recipes.")
    return rows


def _luts(root: Path) -> list[dict[str, Any]]:
    source = (root / "upstream/src/crates/concat-effects/src/cinematic_luts.rs").read_text(encoding="utf-8")
    pattern = re.compile(
        r'\("(concat\.lut-[^"]+)",\s*"([^"]+)",\s*include_str!\("\.\./cinematic-luts/([^"]+)"\)\)'
    )
    rows = []
    folder = root / "upstream/src/crates/concat-effects/cinematic-luts"
    for ident, name, filename in pattern.findall(source):
        lut_path = folder / filename
        if lut_path.is_symlink() or not lut_path.is_file():
            raise AssetSourceUnavailable(f"Cinematic LUT source file is missing or unsafe: {filename}")
        rows.append({
            "id": ident,
            "name": name,
            "file": filename,
            "source_path": f"upstream/src/crates/concat-effects/cinematic-luts/{filename}",
            "license": "AGPL-3.0-or-later (upstream Scene Builder source)",
            "path_exists": True,
        })
    if len(rows) != 10:
        raise AssetSourceUnavailable(f"Expected 10 embedded cinematic LUTs; found {len(rows)}.")
    return rows


def _overlays(root: Path) -> list[dict[str, Any]]:
    base = root / "upstream/src/crates/concat-project/overlay-assets"
    rows = _read_json(base / "catalog.json")
    if not isinstance(rows, list) or len(rows) != 56:
        raise AssetSourceUnavailable("Expected exactly 56 catalogued transparent PNG overlays.")
    result = []
    for item in rows:
        ident = item.get("id")
        filename = f"{ident}.png"
        path = base / filename
        if not isinstance(ident, str) or path.is_symlink() or not path.is_file():
            raise AssetSourceUnavailable(f"Overlay catalogue entry has no PNG: {ident!r}.")
        result.append({
            **item,
            "file": filename,
            "source_path": f"upstream/src/crates/concat-project/overlay-assets/{filename}",
        })
    return result


def build_catalogue(root: Path | None = None) -> dict[str, Any]:
    """Build the source-backed inventory used by the native Studio panel."""
    root = source_root() if root is None else root
    general_text, caption_presets = _text_presets(root)
    fonts, font_aliases, default_font_family = _font_catalogue(root)
    font_fallback_families = _font_fallback_families(root, default_font_family)
    sounds = _rust_sound_rows(root)
    color_looks = _looks(root)
    cinematic_luts = _luts(root)
    overlays = _overlays(root)
    bundled_sound_count = sum(item.get("kind") == "bundled" for item in sounds)
    synthesized_sound_count = sum(item.get("kind") == "synthesized" for item in sounds)
    font_file_count = sum(len(item.get("files", [])) for item in fonts)
    font_license_count = len({item.get("license_path") for item in fonts if item.get("license_path")})
    color_grading_presets = [
        {
            "id": ident,
            "name": name,
            "recipe": None,
            "applyable": False,
            "status": "recipe-source-data-unresolved",
        }
        for ident, name in COLOR_GRADING_PRESET_NAMES
    ]
    counts = {
        "sounds": len(sounds),
        "bundled_wav_sounds": bundled_sound_count,
        "synthesized_sounds": synthesized_sound_count,
        "font_families": len(fonts),
        "font_files": font_file_count,
        "font_license_files": font_license_count,
        "font_fallback_families": len(font_fallback_families),
        "text_presets": len(general_text) + len(caption_presets),
        "general_text_presets": len(general_text),
        "gpu_caption_presets": len(caption_presets),
        "color_looks": len(color_looks),
        "cinematic_luts": len(cinematic_luts),
        "color_grading_presets": len(color_grading_presets),
        "overlays": len(overlays),
    }
    expected = {
        "sounds": 56, "bundled_wav_sounds": 50, "synthesized_sounds": 6,
        "font_families": 37, "font_files": 52, "font_license_files": 37,
        "text_presets": 41, "general_text_presets": 32, "gpu_caption_presets": 9,
        "color_looks": 21, "cinematic_luts": 10, "color_grading_presets": 4,
        "overlays": 56,
    }
    mismatches = [f"{key}={counts[key]} (expected {value})"
                  for key, value in expected.items() if counts[key] != value]
    if mismatches:
        raise AssetSourceUnavailable("Pinned creative asset inventory changed: " + ", ".join(mismatches))
    return {
        "source_repository": SOURCE_REPOSITORY,
        "source_revision": _source_revision(root),
        "sounds": sounds,
        "fonts": fonts,
        "font_aliases": font_aliases,
        "default_font_family": default_font_family,
        "font_fallback_families": font_fallback_families,
        "text_presets": general_text,
        "caption_presets": caption_presets,
        "color_looks": color_looks,
        "cinematic_luts": cinematic_luts,
        "overlays": overlays,
        "color_grading_presets": color_grading_presets,
        "counts": counts,
    }

def resolve_gpu_font_family(family: str) -> str | None:
    if not isinstance(family, str) or len(family) > 256:
        return None
    return _resolve_gpu_font_family_cached(family)


@lru_cache(maxsize=256)
def _resolve_gpu_font_family_cached(family: str) -> str | None:
    """Resolve only documented bundled faces and upstream aliases.

    Cabinet Grotesk is the legacy Concat TextStyle default and resolves to
    the worker's documented Hanken Grotesk default. Unknown custom families
    are rejected rather than silently substituted.
    """
    normalized = family.strip().strip('"').strip("'").strip().casefold()
    if not normalized:
        return None
    catalogue = build_catalogue()
    canonical = {item["family"].casefold(): item["family"] for item in catalogue["fonts"]}
    if normalized in canonical:
        return canonical[normalized]
    aliases = {str(key).casefold(): str(value) for key, value in catalogue["font_aliases"].items()}
    if normalized in aliases:
        target = aliases[normalized]
        return canonical.get(target.casefold())
    if normalized == "cabinet grotesk":
        return catalogue["default_font_family"]
    return None


def build_asset_manifest(root: Path | None = None) -> dict[str, Any]:
    """Create a SHA-256 inventory for the selected offline creative assets."""
    root = source_root() if root is None else root
    catalogue = build_catalogue(root)
    records: list[dict[str, Any]] = []

    def add_record(kind: str, ident: str, name: str, relative: str, license_name: str, metadata: dict[str, Any] | None = None) -> None:
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise AssetSourceUnavailable(f"Creative asset source file is missing or unsafe: {relative}")
        record = {
            "kind": kind,
            "id": ident,
            "name": name,
            "source_path": relative,
            "size_bytes": path.stat().st_size,
            "sha256": _sha256(path),
            "license": license_name,
            "metadata": metadata or {},
        }
        records.append(record)

    for sound in catalogue["sounds"]:
        if sound["kind"] == "bundled":
            add_record("sound", sound["id"], sound["name"], sound["source_path"], "CC0-1.0",
                       {"category": sound["category"], "duration_seconds": sound["duration_seconds"],
                        "default_gain": sound["default_gain"], "source_url": sound["source_url"]})
        else:
            from .service import _builtin_sound_bytes
            payload = _builtin_sound_bytes(sound)
            records.append({
                "kind": "sound", "id": sound["id"], "name": sound["name"],
                "source_path": sound["source_path"], "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "license": "CC0-1.0", "metadata": {
                    "category": sound["category"], "duration_seconds": sound["duration_seconds"],
                    "default_gain": sound["default_gain"], "synthesis": "deterministic-rust-compatible-v1",
                },
            })

    add_record(
        "license", "sfx-upstream-license", "Sound Effects License Notices",
        "upstream/src/crates/concat-api/src/sfx_assets/UPSTREAM-LICENSES.md",
        "CC0-1.0", {"covers": "50 bundled sound effects"},
    )
    for family in catalogue["fonts"]:
        for font in family["files"]:
            add_record("font", f'{family["id"]}:{font["file"]}', family["family"],
                       font["path"], "See accompanying font license file",
                       {"font_file": font["file"], "weight": font["weight"], "italic": font["italic"],
                        "license_path": family["license_path"]})
        add_record("font-license", family["id"] + ":license", family["family"],
                   family["license_path"], "Font vendor license",
                   {"family": family["family"]})

    for preset in catalogue["text_presets"]:
        add_record("text-preset", preset["id"], preset["name"], preset["source_path"],
                   "AGPL-3.0-or-later (upstream definition)", {})
    for preset in catalogue["caption_presets"]:
        add_record("caption-preset", preset["id"], preset["name"], preset["source_path"],
                   "AGPL-3.0-or-later (upstream definition)", {})
    looks_path = "cloud_render/scenebuilder/hybrid/looks_catalogue.json"
    for look in catalogue["color_looks"]:
        add_record("color-look", str(look.get("id", look.get("name", "unknown"))),
                   str(look.get("name", "Unnamed colour look")), looks_path,
                   "AGPL-3.0-or-later (upstream definition)", look)
    for lut in catalogue["cinematic_luts"]:
        add_record("cinematic-lut", lut["id"], lut["name"], lut["source_path"],
                   lut["license"], {"filename": lut["file"]})
    add_record(
        "overlay-catalog", "overlay-catalog-v1", "Transparent Overlay Catalogue",
        "upstream/src/crates/concat-project/overlay-assets/catalog.json",
        "CC0-1.0", {"overlay_count": len(catalogue["overlays"])},
    )
    for overlay in catalogue["overlays"]:
        add_record("overlay", overlay["id"], overlay["name"], overlay["source_path"],
                   overlay["license"], {"category": overlay["category"],
                   "width": overlay["width"], "height": overlay["height"],
                   "tags": overlay.get("tags", []), "origin": overlay.get("origin", "")})

    return {
        "schema_version": 1,
        "source_repository": SOURCE_REPOSITORY,
        "source_revision": catalogue["source_revision"],
        "counts": catalogue["counts"],
        "font_aliases": catalogue["font_aliases"],
        "default_font_family": catalogue["default_font_family"],
        "font_fallback_families": catalogue["font_fallback_families"],
        "color_grading_presets": catalogue["color_grading_presets"],
        "records": records,
    }
