# HyperFame Headless MCP Integration Contract

**Status:** Shared implementation contract; tool implementation and runtime verification are tracked separately.  
**Owner:** Agent 1 — Headless Core & MCP Foundation  
**Branch:** `agent/headless-core`  
**Runtime:** Headless only; no PySide6 GUI imports.

## 1. Purpose and boundaries

This contract defines the common native Python MCP boundary for the 29 assigned Headless-compatible Scene Builder tools. It is the integration point for Agents 2 and 3.

- HyperFame's existing `hyperfame.core.project` document and project-folder format remain the only native project format.
- The MCP server is a separate headless process entry point inside the existing HyperFame Python package, not a second desktop application.
- Importing or starting the Headless MCP package must not import PySide6, create a QApplication, instantiate a window, or depend on the Live/Window backend.
- MCP handlers call shared Python services. They must not implement timeline editing or rendering engines in this foundation.
- A tool is registered only after its handler is implemented and its service dependencies are available. No placeholder or aspirational tools may appear in discovery.
- Project state, filesystem access, revision validation, and media import are shared services rather than duplicated per-agent implementations.

## 2. Registration contract

The public registration entry point is:

```python
register_tools(registry, services)
```

The function registers only the implemented tools and returns their exact registered names.

The registry adapter must support this minimal interface. Every handler accepts one validated arguments dictionary and returns a JSON-serializable result:

```python
registry.register(
    name: str,
    description: str,
    handler: Callable[[dict[str, Any]], Any],
    input_schema: dict[str, Any],
) -> None
```

A FastMCP adapter may translate this call into FastMCP's typed function registration. The adapter must preserve the exact public tool name, description, required fields, optional fields, defaults, enum/constant constraints, and JSON Schema. Duplicate names are fatal and must not silently replace an existing handler.

Agents 2 and 3 must register their tools through the same registry and shared service bundle. They must not create a second MCP server, duplicate project/workspace services, or import GUI modules.

## 3. Shared service bundle

The shared bundle is passed to every module's registration function:

```python
@dataclass
class HeadlessServices:
    projects: ProjectService
    workspace: WorkspaceService
    media: MediaService
    revisions: RevisionService
    logger: logging.Logger
```

### ProjectService

Required interface:

- `list_recent() -> list[dict]`
- `list_recent_history() -> dict` — includes missing paths and presence state.
- `create(location, name, video=None) -> dict`
- `open(path) -> dict`
- `save(path, name=None) -> dict`
- `close(path, save=False) -> dict`
- `get(path) -> dict`
- `summary(path, group_offset=0, group_limit=50) -> dict`
- `set_video(path, video) -> dict`
- `delete(path, expected_name, confirm) -> dict`
- `remove_from_recent(path, confirm) -> dict`
- `revision(path) -> str`
- `validate(path, expected_revision=None) -> dict`

Project operations use the existing `hyperfame.core.project` functions and schema. Do not create a parallel Concat manifest or another project file. An open project is held in a headless session context; `project_save` persists it, while `project_close(save=False)` discards unsaved in-memory changes.

Revision tokens must be deterministic for a specific document snapshot (for example, SHA-256 over canonical JSON). Mutations validate the current in-memory document before applying changes and update the revision atomically. Expose the revision in project reads and mutation results so later agents can implement optimistic concurrency without inventing a second revision system.

### WorkspaceService

Required interface:

- `roots() -> dict`
- `resolve(path, *, allow_missing=False, parent=False) -> Path`
- `list(path, **options) -> dict`
- `inspect(path, **options) -> dict`
- `search(path, **options) -> dict`
- `read(path, max_bytes=...) -> dict`
- `metadata(path) -> dict`
- `hash(path) -> dict`
- `mkdir(path, confirm) -> dict`
- `copy(path, destination, confirm) -> dict`
- `write(path, content, confirm) -> dict`
- `move(path, destination, confirm) -> dict`
- `rename(path, destination, confirm) -> dict`
- `delete(path, confirm) -> dict`

All filesystem access is restricted to explicitly authorized, existing workspace roots. Resolve and verify both source and destination. Reject traversal outside roots, symlinks/reparse points, non-regular files where regular files are required, and hard-linked files for operations whose integrity depends on file identity. Writes are create-only unless the source contract explicitly says otherwise. Copy operations verify the resulting SHA-256. Delete is recoverable Trash only; never fall back to permanent deletion.

Recursive operations are capped at 100,000 entries and an 8-second work slice; text reads are capped at 1 MiB, new text writes and individual keyword files at 32 KiB, cumulative keyword scanning at 2 MB per call, and result pages at 100 rows. Continuation tokens are random, single-use, process-local, expire after two minutes, and are bound to the original operation, authorized root, and scan arguments.

Bound recursive scans, text reads, keyword inspection, and output pages. Continuation cursors must be validated against the original root and scan arguments; a cursor must never expand authorization.

### MediaService

Required interface:

- `probe(path) -> dict`
- `import_media(project_path, file, copy_to_project=False, provenance=None) -> dict`
- HyperFame extension: `inventory(project_path, folders=None, offset=0, limit=50, expected_project_revision=None, expected_inventory_revision=None, include_duplicates=True) -> dict`

Media probing is read-only. Import uses HyperFame's existing `MediaAsset` dictionary shape (`asset_id`, `path`, `relative_path`, `filename`, `media_type`, `extension`, size, stream and duration fields), preserving compatibility with the C Builder and Concat bridge. Original source files are preserved; import optionally copies into the project's `media/` directory. A project-local copy is bounded, collision-safe, hashed after copying, and idempotent for an identical already-imported file. A previously linked asset can be upgraded to a project-local copy without creating a duplicate asset. Caller-supplied provenance is recorded separately from facts independently measured by HyperFame.

### RevisionService

Required interface:

- `read(project_path, document) -> str`
- `validate(project_path, document, expected_revision=None) -> None`
- `after_mutation(project_path, document) -> str`

Revision checks are shared across all headless modules. A later agent must not introduce a module-specific revision counter or bypass validation.

## 4. Assigned tool catalogue

The exact 29 public names are stable. Descriptions and schemas must be ported from the upstream `concat-mcp` catalogue and `concat-api` request definitions, then adapted only where HyperFame's existing project model requires it.

### Core, project and editor state (14)

| Tool | Arguments | Required behavior |
|---|---|---|
| `concat_version` | none | Report HyperFame API/build version, `mode=headless`, and actual implemented capabilities. |
| `project_list` | none | Existing recent projects, newest first. |
| `project_recent_list` | none | Exact recent history, including missing folders and presence state. |
| `project_delete` | `path`, `expectedName`, `confirm=true` | Recycle only the exact closed project confirmed by the caller; no permanent-delete fallback. |
| `project_remove_from_recent` | `path`, `confirm=true` | Remove only a missing project history entry; never delete files. |
| `project_create` | `location`, `name`, optional `video` | Create a new HyperFame project folder using the existing project format, then open it. Never overwrite an existing project. |
| `project_open` | `path` | Open an existing HyperFame project and return its summary. |
| `project_save` | `path`, optional `name` | Persist the open project atomically; optional name changes its display title. |
| `project_close` | `path`, optional `save=false` | Close the session; save first only when requested. |
| `project_summary` | `path`, optional `groupOffset`, `groupLimit` | Compact counts, paged trackGroups, frame settings and duration. Compound clipGroups and overlayGroups are reported as unsupported, not fabricated. |
| `editing_capabilities` | none | Versioned capability report for tools genuinely available in this Headless build. |
| `editor_readiness` | none | Report GUI state as unsupported in Headless mode and provide headless service readiness. |
| `project_get` | `path` | Return the current in-memory project document and its revision. |
| `project_set_video` | `path`, `video` | Validate and update frame width, height and rational frame rate in the active project document. |

The `video` object uses `width`, `height`, `rateNum`, and `rateDen`, plus optional `colorSpace` (`sdr`, `hlg`, or `pq`). Validate positive dimensions and a positive denominator; derive HyperFame's stored FPS without losing the supplied rational rate where the project model permits it.

### Filesystem and workspace (13)

| Tool | Arguments | Required behavior |
|---|---|---|
| `filesystem_roots` | none | List only configured/approved existing roots and their limits. |
| `filesystem_list` | `path`; bounded paging options | List direct children only. |
| `filesystem_inspect` | `path`; bounded paging, `maxDepth`, continuation options | Bounded recursive counts and logical bytes; disclose partial scans. |
| `filesystem_search` | `path`; optional `filename`, `extension`, `keyword`, paging and continuation options | Search authorized names and supported bounded text only. |
| `filesystem_read` | `path`, optional `maxBytes` | Read bounded UTF-8 or BOM-marked UTF-16 text/metadata only. |
| `filesystem_metadata` | `path` | Return metadata for an authorized regular file or folder. |
| `filesystem_hash` | `path` | Stream SHA-256; reject unsafe file identity such as multiple hard links. |
| `filesystem_mkdir` | `path`, `confirm=true` | Create one directory beneath an existing authorized parent. |
| `filesystem_copy` | `path`, `destination`, `confirm=true` | Copy a regular file, verify SHA-256, never overwrite. |
| `filesystem_write` | `path`, `content`, `confirm=true` | Create a new UTF-8 text file, verify SHA-256, never overwrite. |
| `filesystem_move` | `path`, `destination`, `confirm=true` | Move a regular file within authorized workspace; refuse project manifests and overwrites. |
| `filesystem_rename` | `path`, `destination`, `confirm=true` | Rename a regular file without overwriting. |
| `filesystem_delete` | `path`, `confirm=true` | Move a regular file to recoverable Trash; never permanently delete. |

The original bounded limits are retained: 100,000 enumerated entries, 100 results per page, 32 KiB for write/keyword text, and 1 MiB maximum text read. Recursive work is time-bounded and reports skipped/inaccessible content.

### Media import and inspection (2)

| Tool | Arguments | Required behavior |
|---|---|---|
| `media_probe` | `path` | Report file size, duration, streams, dimensions, frame rate and codecs without changing a project. |
| `media_import` | `path`, `file`, optional `copyToProject=false`, optional `provenance` | Add media to the open project's asset bin; preserve the source and return the imported asset ID. |

## 4A. HyperFame media inventory extension

The upstream assigned catalogue remains exactly 29 Scene Builder tools. HyperFame additionally registers `media_inventory` as a product-specific extension; it does not replace or rename any upstream tool.

- Input: open project `path`, optional authorized `folders` (maximum 16), bounded `offset` and `limit`, optional `expectedProjectRevision` and `expectedInventoryRevision`, and optional `includeDuplicates`.
- Automatic folder discovery recognizes `Clips`, `Supporting clips`, `Narration`, `Music`, project intro folders, `media`, `audio`, and common SFX folder names.
- Each asset returns a stable ID, path, type, extension, size, available duration/dimensions/frame rate, source group, and status: `used`, `unused`, `library_only`, or `missing`.
- Duplicate groups are confirmed by SHA-256 when same-type, same-size candidates are no larger than 1 GiB. Larger candidates are reported as unverified rather than claimed as duplicates.
- The first page returns an `inventoryRevision`. Later pages must supply that exact token. The service rechecks file paths, sizes and modification timestamps and rejects changed inventories with a conflict instead of mixing snapshots.
- Inventory is read-only. It does not copy, move, rename, delete, or rewrite source media or project assets.
- The tool is a text/metadata inventory. It does not claim the upstream C Builder contact-sheet visual-preview or AI timeline-generation capabilities.

## 5. Error handling and logging

- Use stable error categories: invalid arguments, unauthorized path, missing resource, conflict/stale revision, refused operation, dependency unavailable, and internal failure.
- Do not leak stack traces, credentials, full environment variables, or unrelated filesystem paths to MCP callers.
- Log tool name, duration, outcome category, project identity, and bounded safe metadata. Never log media bytes or secrets.
- Errors must be deterministic and actionable. A refused mutation must leave the project and filesystem unchanged.
- For operations that can partially fail, use temporary files and atomic publication; clean temporary artifacts on failure.

## 6. Module boundaries for Agents 2 and 3

- Agent 1 owns the registry, `HeadlessServices`, project/workspace/media/revision services, path authorization, common errors, and this contract.
- Agent 2 owns only its assigned editing/timeline tool handlers and domain logic. It consumes `services.projects`, `services.revisions`, and the shared registry.
- Agent 3 owns only its assigned engine/production tool handlers and domain logic. It consumes the same shared services and registry.
- Agents 2 and 3 must not change the project file format, create another MCP server, register duplicate names, or add PySide6 dependencies to Headless imports.
- Cross-agent changes to this contract require coordination with Agent 1.

## 7. Testing and acceptance

The implementation test suite must cover:

1. Exact discovery of all 29 assigned names with no duplicates or unimplemented placeholders.
2. Required/optional JSON Schema fields, defaults, enum/constant constraints, and invalid-input rejection.
3. Project create/open/get/save/close, recent history, missing entries, deletion confirmation, and revision changes.
4. Filesystem root authorization, traversal rejection, symlink/reparse rejection, hard-link refusal, bounded reads/scans, and continuation cursor validation.
5. Create-only write, verified copy, move/rename no-overwrite behavior, and recoverable Trash behavior.
6. Media probe and import with both linked-source and project-copy modes.
7. Error mapping, safe logs, and Headless imports without PySide6 or QApplication.

A test is not considered passed unless it is executed in the repository's supported Python environment. Static inspection or an unexecuted test file must not be reported as a passing test.

## 8. Upstream source and licence

The source catalogue and Headless implementation are in Scene Builder's `upstream/src/crates/concat-mcp/`, with request definitions in `upstream/src/crates/concat-api/src/message.rs`. The relevant upstream files carry `AGPL-3.0-or-later` notices. Any source-derived port must retain the applicable AGPL notice and upstream attribution; do not apply the separate Scene Builder permission-only notice to AGPL-covered material. The module retains the full text at `../../src/hyperfame/modules/headless_mcp/LICENSE-AGPL-3.0-or-later.txt`. Keep third-party notices intact.

## 9. Current implementation status

**Implemented on `agent/headless-core`:**

- Transport-neutral `ToolRegistry` with duplicate-name rejection, discovery and JSON-schema argument validation.
- Shared `HeadlessServices`, `ProjectService`, `WorkspaceService`, `MediaService`, and `RevisionService`.
- All 29 assigned Agent-1 tool names registered with implemented handlers and JSON object input schemas, plus the read-only HyperFame `media_inventory` extension.
- Optional stdio MCP transport in `hyperfame.modules.headless_mcp.server`.
- Headless execution imports no PySide6 modules.
- Workspace roots are explicit and narrow; filesystem operations reject traversal, symlinks/reparse points, multiple hard links, overwrites and independent project-manifest changes.
- Project deletion and filesystem deletion use recoverable workspace Trash, not permanent deletion.
- Media import preserves original sources, supports project-local copies, verifies SHA-256 and records supplied provenance separately.
- Agent 2 and Agent 3 integration uses the same `register_tools(registry, services)` contract.

**Verification:**

- GitHub Actions workflow: `.github/workflows/headless-mcp.yml`.
- Python compile check: passed on Ubuntu and Windows (Python 3.11).
- MCP SDK server registration and initialization-options smoke test: passed on both platforms.
- Acceptance tests cover the 29 assigned Agent-1 tools plus the HyperFame media inventory extension, project lifecycle, filesystem safety, media probing/import, revision-bound inventory paging, duplicate verification and GUI-free imports.
- The tests cover exact 29-tool discovery, schema rejection, project lifecycle and revisions, recent history, recoverable deletion, filesystem operations and authorization, continuation cursors, media probing/import, and GUI-free imports.

**Known limitations:**

- The current HyperFame project model does not contain Scene Builder's compound overlay-group model; `project_summary` explicitly reports overlay groups as unsupported.
- GUI editor readiness fields are unsupported in Headless mode and are reported as such.
- `media_probe` returns basic metadata and a warning when `ffprobe` is unavailable.
- Agents 2 and 3 must add their own domain tools through this registry; this foundation does not claim to implement timeline editing or rendering.
