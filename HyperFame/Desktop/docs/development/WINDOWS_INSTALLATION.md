# Windows installation, updates and uninstall

## First installation (Windows 10/11)

Open PowerShell as your normal user. Download the current installer from the official
repository and run it (review the script before execution):

```powershell
$installer = Join-Path $env:TEMP 'hyperfame-install-desktop.ps1'
Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/dilshadshahsyed883-cmd/hyperfame/main/HyperFame/Desktop/scripts/install-desktop.ps1' -OutFile $installer
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $installer
```

If Windows blocks a downloaded script, review the file and use `Unblock-File -LiteralPath $installer` before retrying. If repository access requires authentication, clone using your authorized Git client and run
`HyperFame\Desktop\scripts\install-desktop.ps1` from that checkout instead.

Setup checks Git, Python (3.10+), FFmpeg and FFprobe; it attempts per-user WinGet
installation of missing prerequisites, and reports a clear failure if WinGet is
unavailable or cannot complete the installation. It creates the dedicated venv,
installs the advanced dependency set by default (including both Python MCP transports), provisions Node.js and HyperFrames, tests the application import
and FFmpeg, automatically downloads and validates the complete pinned Creative Assets library for both base and advanced profiles, and creates a **HyperFame Studio** shortcut on the actual Windows
Desktop with the bundled original HyperFame icon, also used by the application window. Use `-Base` for the smaller base profile or `-StartMenu` to add a Start
Menu shortcut. The shortcut launches without a console, does not autostart at
login, and records startup failures.

## Existing installations and updates

Close Studio and all its rendering/background tasks first. To migrate a legacy
local updater to the repository-managed scripts, run the first-install command
once, or run the new installer from the downloaded repository. Run that same first-install command once when migrating from a previous installer that did not provision advanced dependencies. It reuses the
same `%LOCALAPPDATA%\HyperFame\app` and `runtime\.venv` locations. If Git uses
a local mirror or an unexpected origin, setup stops rather than replacing it.

After that the existing update command continues to work:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\HyperFame\update-desktop.ps1"
```

The updater fetches origin/main and stages **only** HyperFame/Desktop. It does not
switch branches, reset the checkout, alter other product folders, or initialize
submodules in the product checkout. The advanced dependency helper fetches the pinned HyperFrames source into a separate versioned runtime cache. Any previous Desktop files (including local edits) are retained in a
timestamped backup. A previously initialized HyperFrames vendor checkout is
copied forward. The updated Desktop is import-tested before and after swapping
the folder; an unsuccessful initial rename never triggers deletion of the old
Desktop. Note that this Desktop-only overlay can make the working tree appear
modified relative to its checked-out Git commit. Do Git development in a
separate checkout. A dependency change or a missing/broken virtual environment triggers a rebuild at the original installed path. The old environment is moved to a recovery backup and restored on failure, together with old Desktop source, root launchers, shortcuts, dependency state and the CLI version marker. Versioned Node/CLI/source downloads may remain as reusable caches after a failure; the active version is published only after preflight. An abrupt power loss is not covered by in-process rollback; see the backup and setup log.
Setup refuses a running Studio rather than forcibly stopping it.

## Installed layout

```text
%LOCALAPPDATA%\HyperFame\
  app\                       Git checkout (Desktop-only updates)
  runtime\.venv\             Python environment
  runtime\node\              Managed portable Node.js, when needed
  runtime\hyperframes-source\ Pinned official HyperFrames source checkout
  runtime\hyperframes-cli\   Versioned official npm CLI and active version
  runtime\creative-assets\   Audited sparse Scene Builder asset checkout (versioned)
  data\logs\                 setup/startup logs
  backups\                   previous Desktop folders
  install-desktop.ps1
  update-desktop.ps1
  uninstall-desktop.ps1
  launch.pyw
%APPDATA%\HyperFame\           Existing application settings, logs and projects
```

No automatic migration of existing settings or projects is performed. Projects
at custom locations are also untouched. Keep backups until you verify the
update. The Desktop app uses its existing Roaming AppData layout, not a newly
invented settings location.

## Creative Assets

Both profiles fetch the pinned Scene Builder source revision `8413f34e3ebbef8547272a23502c1998f0dc4995` using a shallow sparse checkout of the catalogue and required asset paths only. The installer verifies the source revision, clean checkout, 56 sound effects (50 bundled WAVs plus six deterministic sounds), 37 font families, 56 overlays, 10 LUTs, 21 color looks, 41 text presets, and SHA-256 asset manifest with license notices. A valid cache is reused on updates, and a damaged/edited cache is retained in a separate recovery directory before replacement. Personal user-imported assets are not downloaded or replaced. Four legacy color grading names still lack resolved recipes; catalogued assets do not make those recipes applyable.

## Optional engines

The default advanced profile automatically installs/checks Node.js 22.19+ and npm (reusing a compatible installation or downloading a checksum-verified portable Node 22 LTS archive), the source revision pinned by the HyperFrames gitlink, the matching published official `hyperframes` npm CLI and its runtime dependencies, the CLI's pinned rendering browser, Playwright Chromium, PowerShell MCP and headless MCP Python dependencies. It checks CLI version, browser availability and Python imports before success. Source and CLI installs are versioned under `runtime` and reused on updates. The source checkout is for reference; the official published CLI supplies built JavaScript, so building the Bun monorepo is not required. HyperFrames example media tracked through Git LFS remains as pointer files; setup deliberately disables LFS smudge for this reference checkout, including on PCs with a stale global LFS filter and no Git LFS executable. The separately verified Creative Assets library is unaffected. Existing explicit CLI configuration and disabled feature settings are respected. New settings enable HyperFrames when the managed CLI is ready.

`-Base` skips advanced engine/browser/MCP setup. The installer uses WinGet's supported scope for Tesseract OCR, including machine scope when needed; Windows may request normal administrator approval. It verifies the executable and English OCR language data, records the detected path, and reuses existing installations. If unavailable, OCR is reported as optional/manual. Image Downloader uses Selenium Manager's matching Chrome for Testing/ChromeDriver pair, ignoring stale binaries on PATH. A local about:blank smoke test verifies browser/driver compatibility. Playwright Chromium remains independent. The CPU encoder is tested on a small synthetic frame and NVENC is probed without requiring an NVIDIA GPU. Results are recorded in data/readiness.json. A missing optional engine produces a warning, not a false success for that feature. GPU Worker runs remotely; CUDA/NVENC and NVIDIA drivers are not installed by the Desktop installer. API keys and remote GPU credentials remain user configuration. Advanced setup generates local stdio examples in data/mcp-client.example.json and data/mcp-powershell-client.example.json. Review and import the desired example into your authorized MCP client; setup does not change any client, expose a server, or grant remote access. No account sign-in or paid render is performed by setup.

## Uninstall

Close Studio and run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\HyperFame\uninstall-desktop.ps1"
```

This moves the Desktop and runtime directories into a recovery backup and removes
the installed shortcuts. It deliberately retains the Git checkout's other
products, settings, project files and recovery scripts. System prerequisites
are not removed because other applications may use them. Reinstall using the
first-install command. Use `-WhatIf` to preview the operation.

## Safe cleanup

After closing Studio, run `cleanup-desktop.ps1` from the installation root to preview old versioned CLI caches. Add `-IncludeBackups` to include old setup backups; `-Apply` requests deletion with confirmation. It preserves active CLI, recent backups, uninstall recovery, source checkouts, projects and settings. No backups are deleted automatically.

## Verification

Run the installer on a clean Windows machine, check the shortcut and create a
test project. Close Studio and run the updater, then verify that the project and
settings remain intact. Test uninstall and reinstall using a disposable account.

The Desktop installer checks GitHub workflow includes a disposable Windows runner smoke test (install, update, uninstall and reinstall), launched using the `install_smoke` workflow_dispatch input or an explicitly tagged `[installer smoke]` push. This does not substitute for testing on a bare Windows 10/11 device with WinGet prerequisites missing.

## ChatGPT tunnel client (advanced profile)

The installer downloads the official full OpenAI tunnel-client `v0.0.21` Windows release for AMD64 or ARM64, verifies its published SHA-256 archive checksum and executable version, and preserves the bundled companion and license notices. It installs to `%LOCALAPPDATA%\\ConcatTunnel\\v0.0.21\\tunnel-client.exe` and reuses a previously verified binary. Any existing, differing version-folder files are backed up before replacement. A Windows policy that blocks the executable or a network/download problem is reported in `data/readiness.json`; setup does not disable Windows security controls. Existing configured executable paths, tunnel IDs, credentials and connection preferences are preserved. On the first Studio launch, an empty tunnel-client path is automatically populated. The installer does not create a tunnel, register an endpoint, sign in, start the client service, or enable remote automation. The shared ConcatTunnel directory is retained on uninstall.
