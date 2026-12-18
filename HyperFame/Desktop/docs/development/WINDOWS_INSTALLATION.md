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
installs the advanced dependency set by default, tests the application import
and FFmpeg, and creates a **HyperFame Studio** shortcut on the actual Windows
Desktop with the bundled original HyperFame icon, also used by the application window. Use `-Base` for the smaller base profile or `-StartMenu` to add a Start
Menu shortcut. The shortcut launches without a console, does not autostart at
login, and records startup failures.

## Existing installations and updates

Close Studio and all its rendering/background tasks first. To migrate a legacy
local updater to the repository-managed scripts, run the first-install command
once, or run the new installer from the downloaded repository. It reuses the
same `%LOCALAPPDATA%\HyperFame\app` and `runtime\.venv` locations. If Git uses
a local mirror or an unexpected origin, setup stops rather than replacing it.

After that the existing update command continues to work:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\HyperFame\update-desktop.ps1"
```

The updater fetches origin/main and stages **only** HyperFame/Desktop. It does not
switch branches, reset the checkout, alter other product folders, or initialize
submodules. Any previous Desktop files (including local edits) are retained in a
timestamped backup. A previously initialized HyperFrames vendor checkout is
copied forward. The updated Desktop is import-tested before and after swapping
the folder; an unsuccessful initial rename never triggers deletion of the old
Desktop. Note that this Desktop-only overlay can make the working tree appear
modified relative to its checked-out Git commit. Do Git development in a
separate checkout. Dependency installation happens before the swap; pip may
change the existing environment even if the later source update fails.
Setup refuses a running Studio rather than forcibly stopping it.

## Installed layout

```text
%LOCALAPPDATA%\HyperFame\
  app\                       Git checkout (Desktop-only updates)
  runtime\.venv\             Python environment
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

## Optional engines

The advanced Python profile includes browser automation and OCR libraries.
For features requiring them, install Chromium for Playwright and the Tesseract
application separately; HyperFrames requires its own supported Node.js/CLI
setup. A Chrome-compatible browser may be needed for web image discovery.
GPU Worker runs remotely; CUDA/NVENC and NVIDIA drivers are not installed by
the desktop installer. Optional vendor submodules are not downloaded by
default. API keys and remote GPU credentials remain user configuration.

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

## Verification

Run the installer on a clean Windows machine, check the shortcut and create a
test project. Close Studio and run the updater, then verify that the project and
settings remain intact. Test uninstall and reinstall using a disposable account.
