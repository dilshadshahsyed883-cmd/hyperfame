# HyperFame Project and Output Storage

HyperFame uses one permanent shared storage directory on the Windows Desktop:

`Desktop/HyperFame/Zip and Project Folder/`

All new native project folders are created directly inside this directory. Final FFmpeg and HyperFrames renders, original-format GPU Worker ZIP packages, and separately exported timeline, Concat and caption files are also saved directly into this same directory.

There are no separate `Projects`, `ZIP`, or `Output` subdirectories. Project-internal working folders (media, audio, temporary render work and engine workspaces) remain inside each project folder where existing engines require them.

The application creates the shared directory automatically when it starts or when a storage operation runs. Existing projects opened from another location remain usable; new projects and exported deliverables use the shared directory. Existing files are never overwritten: repeated output names receive a numbered suffix.

Media imported through HyperFame MCP is copied into the project's `media/` folder by default, SHA-256 verified, and recorded with project-relative `path` and `relative_path` values. External linking remains available only when `copyToProject=false` is explicitly requested. The native Browser Preview resolves the canonical path first and falls back to legacy `relative_path` and `original_path` entries so older linked-media projects continue to preview when their source files are available.
