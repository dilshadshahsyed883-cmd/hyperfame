# HyperFame Project and Output Storage

HyperFame uses one permanent shared storage directory on the Windows Desktop:

`Desktop/HyperFame/Zip and Project Folder/`

All new native project folders are created directly inside this directory. Final FFmpeg and HyperFrames renders, original-format GPU Worker ZIP packages, and separately exported timeline, Concat and caption files are also saved directly into this same directory.

There are no separate `Projects`, `ZIP`, or `Output` subdirectories. Project-internal working folders (media, audio, temporary render work and engine workspaces) remain inside each project folder where existing engines require them.

The application creates the shared directory automatically when it starts or when a storage operation runs. Existing projects opened from another location remain usable; new projects and exported deliverables use the shared directory. Existing files are never overwritten: repeated output names receive a numbered suffix.

Media imported through HyperFame MCP is copied into the project's `media/` folder by default, SHA-256 verified, and recorded with project-relative `path` and `relative_path` values. External linking remains available only when `copyToProject=false` is explicitly requested. The native Browser Preview resolves the canonical path first and falls back to legacy `relative_path` and `original_path` entries so older linked-media projects continue to preview when their source files are available.

## Cache and working files

Native project creation initializes `cache/.hyperfame-managed/previews/` alongside the existing media, audio, exports and thumbnails directories. Existing projects are not relocated or rewritten. Modules create working namespaces only when needed:

- `cache/.hyperfame-managed/previews/`: generated thumbnails and waveforms, automatically evicted on opening a project after 30 days or when over 256 MiB (recent writes are spared). Settings → General → Project cache shows total cache and clearable preview usage.
- `cache/.hyperfame-managed/browser/`: disposable native browser preview sessions (removed when stopped; read-only projects fall back to app cache).
- `cache/.hyperfame-managed/render-native/`, `render-legacy/`, `hyperframes/`, `gpu-bundle/`, `narration/`, and `image-finish/`: isolated temporary job directories, removed when their scoped jobs complete, fail or cancel. Existing destination-side atomic restore staging stays on its destination volume.
- `cache/image-download-*/`: image download originals; removed only following verified publication. Failed or unprocessed originals are retained for recovery.
- Windows `%LOCALAPPDATA%/HyperFame/cache/` (Linux `$XDG_CACHE_HOME/HyperFame/cache/` or `~/.cache/HyperFame/cache/`): shared voice preview sample, NFL range-download cache (existing extractor pruning policy), and fallback browser sessions.

Only known generated preview PNGs inside the managed preview namespace are eligible for automatic or manual eviction. Active work, recoverable source downloads, user media, legacy cache folders, authored `.hyperfame/hyperframes/`, settings, and final deliverables are never swept. Interrupted jobs left by a process crash and legacy caches are deliberately preserved rather than guessed to be disposable. Inventory and the legacy image scanner exclude cache directories.
