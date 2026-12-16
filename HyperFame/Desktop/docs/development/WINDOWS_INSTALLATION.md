# Windows Installation and Desktop Shortcut Plan

## Decision

Install HyperFame under the current Windows user's Local AppData directory, keep the Git repository and Python runtime off the Desktop, and create a normal Windows desktop shortcut for one-click launch.

This document records the agreed installation approach. It is a design/implementation plan, not a claim that the installer, shortcut, silent launcher or updater already exists.

## Target directory layout

Use:

```text
%LOCALAPPDATA%\HyperFame\
├── app\                         # Git clone of dilshadshahsyed883-cmd/hyperfame
│   ├── .git\
│   ├── HyperFame\
│   │   ├── Desktop\             # PySide6 desktop application
│   │   ├── HyperFame-Web\             # Independent FastAPI website
│   │   └── GPU-Worker\          # Remote GPU Worker integration guide
│   ├── Source\                  # Original imported source and pinned Scene Builder source
│   └── README.md
├── runtime\
│   └── .venv\                  # Dedicated Python virtual environment
├── data\
│   ├── settings\               # User/application settings
│   ├── logs\                   # Startup, application and updater logs
│   ├── cache\                  # Re-creatable cache
│   └── temp\                   # Temporary processing files
└── projects\                   # Default user projects; never overwritten by code updates
```

The installer must expand `%LOCALAPPDATA%` for the signed-in Windows user. Do not hard-code a Windows username or assume the Desktop is at a fixed path.

## Desktop shortcut

Create a shortcut named **HyperFame Studio** on the current user's Desktop. An optional Start Menu shortcut may also be created.

The shortcut should launch a dedicated `.pyw` bootstrap/launcher using the virtual environment's `pythonw.exe`, with `app\HyperFame\Desktop\src\` added to the Python import path. The working directory must be `app\HyperFame\Desktop\`.

Expected behavior:

- One-click launch without an ordinary console window.
- No automatic launch at Windows sign-in.
- Capture stdout/stderr and startup exceptions in `data\logs\`.
- Show a useful Windows error dialog if startup fails, with the log location.
- Keep the existing interactive/development `run.bat` available for troubleshooting.

Do not hide errors silently. A no-console launch must still leave enough diagnostics to troubleshoot failures.

## Installation flow

A future PowerShell installer (for example, `install.ps1`) should:

1. Check that Git and a supported Python 3 installation are available.
2. Create the Local AppData directory layout.
3. Clone the repository's `main` branch into `app\` (or update an existing clean checkout).
4. Create the dedicated virtual environment under `runtime\.venv\`.
5. Install the selected dependency set from `HyperFame\Desktop\requirements\`.
6. Create the `HyperFame Studio` Desktop shortcut.
7. Optionally create a Start Menu shortcut.
8. Run a lightweight import/startup preflight and report success or the exact failure.
9. Never require administrator privileges for a per-user installation.

The default install should not download optional upstream repositories unnecessarily. HyperFame's GPU ZIP exporter uses its native packager and does not require or initialize the Scene Builder source submodule. Initialize the official HyperFrames submodule at `HyperFame\\Desktop\\vendor\\HyperFrames` only when that optional engine is selected. Neither optional component is required for the base desktop launch.

On the first GPU ZIP export, the desktop exporter automatically checks for the pinned Scene Builder source and runs `git submodule update --init -- Source/Scene-Builder` from the HyperFame checkout when it is missing. Users should not need to run this command manually. The exporter verifies the original packager files before continuing and reports a clear setup, network, or Git error only if automatic initialization cannot complete.

## Updates and data protection

A future updater (for example, `update.ps1`) should:

- Fetch and fast-forward the installed checkout from `origin/main`.
- Refuse to overwrite or reset a checkout with local Git modifications; report the issue instead.
- Update only the selected/initialized submodules when requested.
- Reconcile Python dependencies using the canonical requirement files.
- Write update logs under `data\logs\`.
- Keep settings, logs, cache, temporary files and projects outside the Git checkout.
- Never run `git reset --hard` or delete the user's project/data directories as part of a routine update.

If an update fails, preserve the previous user data and provide a clear recovery message. Any future database or project-format migrations must be explicit and versioned.

## Dependency policy

Use the canonical files under `HyperFame\Desktop\requirements\`:

- `requirements/base.txt` for the desktop shell.
- `requirements/ai-video-studio.txt` for AI Video Studio.
- `requirements/powershell-mcp.txt` for PowerShell MCP.
- `requirements/advanced.txt` for the combined advanced feature set.

The installer should offer a minimal/base install and an advanced install. It must not install CUDA/NVENC worker runtime dependencies into the desktop environment: the original GPU Worker remains a separately deployed service.

## Security and configuration

- Keep user settings and logs outside the Git repository.
- Do not write API keys, bearer tokens or passwords into source files, command-line arguments, shortcut properties or ordinary plaintext logs.
- Use Windows-protected credential storage (Credential Manager or DPAPI-backed storage) for secrets when persistent secret storage is implemented.
- Do not enable Windows startup/autostart by default.
- Restrict installer and updater operations to the HyperFame installation directory and explicitly selected optional components.

## Uninstallation

A future uninstaller should remove the application checkout, virtual environment and shortcuts. It should preserve `data\` and `projects\` by default, clearly offering a separate, explicit option to delete user data.

## Implementation checklist

- [ ] Add a per-user PowerShell installer.
- [ ] Add a `.pyw` launcher with reliable file logging and startup error reporting.
- [ ] Create Desktop (and optional Start Menu) shortcuts.
- [ ] Store runtime, settings, logs and cache under Local AppData.
- [ ] Keep projects separate from Git-managed application code.
- [ ] Add a safe fast-forward updater with dirty-tree protection.
- [ ] Add optional submodule setup for GPU Worker and HyperFrames.
- [ ] Add install, launch, update and uninstall verification on Windows.

## Current status

**Planned, not yet implemented.** The repository currently has a development launcher at `HyperFame\Desktop\run.bat`. This plan does not imply that a per-user installer, desktop shortcut, silent launcher, updater or uninstaller has already been committed.
