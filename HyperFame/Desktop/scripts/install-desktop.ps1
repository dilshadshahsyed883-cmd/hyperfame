# HyperFame per-user Windows installer and Desktop-only updater.
[CmdletBinding()]
param([switch]$Update, [switch]$Base, [switch]$StartMenu)
$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:LOCALAPPDATA 'HyperFame'
$Repo = Join-Path $Root 'app'
$Target = Join-Path $Repo 'HyperFame\Desktop'
$Data = Join-Path $Root 'data'
$Logs = Join-Path $Data 'logs'
$Backups = Join-Path $Root 'backups'
$Venv = Join-Path $Root 'runtime\.venv'
$Python = Join-Path $Venv 'Scripts\python.exe'
$PythonW = Join-Path $Venv 'Scripts\pythonw.exe'
$RepoUrl = 'https://github.com/dilshadshahsyed883-cmd/hyperfame.git'
$Stage = Join-Path $Root ('desktop-stage-' + [guid]::NewGuid().ToString('N'))
$Mutex = New-Object System.Threading.Mutex($false, 'Local\HyperFameDesktopMaintenance')
$Locked = $false
$Transcript = $false
$ExitCode = 0
$MovedOld = $false
$MovedNew = $false
$MovedVenv = $false
$CreatedVenv = $false
$Recovery = $null
$FileSnapshots = @()
$RollbackErrors = @()

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Exe failed (exit $LASTEXITCODE)."
    }
}

function Refresh-Path {
    $paths = @($env:Path, [Environment]::GetEnvironmentVariable('Path','Machine'),
        [Environment]::GetEnvironmentVariable('Path','User'),
        (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Launcher'))
    $env:Path = ($paths | Where-Object { $_ }) -join ';'
}

function Install-Prerequisite {
    param([string]$Command, [string]$Package)
    if (Get-Command $Command -ErrorAction SilentlyContinue) { return }
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "$Command is missing. Install $Package or Microsoft App Installer (winget), then retry."
    }
    Write-Host "Installing $Package for current user..."
    Invoke-Checked 'winget.exe' @('install','--id',$Package,'--exact','--source','winget','--scope','user',
        '--accept-package-agreements','--accept-source-agreements','--disable-interactivity')
    Refresh-Path
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) {
        throw "$Command is still unavailable. Open a new PowerShell window and retry."
    }
}

function Assert-StudioClosed {
    # Check the actual installed interpreter, not unrelated Python processes.
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.ExecutablePath -and
            ($_.ExecutablePath -ieq $Python -or $_.ExecutablePath -ieq $PythonW) }
    if ($running) { throw 'Close HyperFame Studio and its running jobs before setup.' }
}

function New-StudioShortcut {
    param([string]$Path)
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $PythonW
    $link.Arguments = '"' + (Join-Path $Root 'launch.pyw') + '"'
    $link.WorkingDirectory = $Target
    $icon = Join-Path $Target 'src\hyperfame\assets\HyperFame.ico'
    if (Test-Path -LiteralPath $icon) { $link.IconLocation = "$icon,0" }
    else { $link.IconLocation = "$PythonW,0" }
    $link.Description = 'HyperFame Studio'
    $link.Save()
}

try {
    try { $Locked = $Mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $Locked = $true }
    if (-not $Locked) { throw 'HyperFame is running or another setup operation is in progress.' }
    Assert-StudioClosed
    New-Item -ItemType Directory -Force -Path $Root,$Data,$Logs,$Backups,(Join-Path $Root 'runtime') | Out-Null
    $Log = Join-Path $Logs ('desktop-setup-' + (Get-Date -Format 'yyyyMMdd-HHmmssfff') + '.log')
    Start-Transcript -Path $Log | Out-Null
    $Transcript = $true
    Refresh-Path
    Install-Prerequisite 'git.exe' 'Git.Git'
    Install-Prerequisite 'ffmpeg.exe' 'Gyan.FFmpeg'
    if (-not (Get-Command ffprobe.exe -ErrorAction SilentlyContinue)) {
        throw 'FFprobe is missing. Install a complete FFmpeg package and retry.'
    }

    if (-not (Test-Path -LiteralPath (Join-Path $Repo '.git'))) {
        if ($Update) { throw 'HyperFame is not installed. Run install-desktop.ps1 first.' }
        if (Test-Path -LiteralPath $Repo) { throw "$Repo exists but is not a Git checkout. No files were overwritten." }
        Invoke-Checked 'git.exe' @('clone','--branch','main','--no-recurse-submodules',$RepoUrl,$Repo)
    }
    $origin = (& git.exe -C $Repo remote get-url origin)
    if ($LASTEXITCODE -ne 0 -or $origin -notmatch '^(https://github\.com/|git@github\.com:)dilshadshahsyed883-cmd/hyperfame(?:\.git)?/?$') {
        throw 'The installed app does not point to the official HyperFame GitHub repository.'
    }
    Invoke-Checked 'git.exe' @('-C',$Repo,'fetch','--no-tags','origin','refs/heads/main:refs/remotes/origin/main')
    New-Item -ItemType Directory -Path $Stage | Out-Null
    $Zip = Join-Path $Stage 'desktop.zip'
    Invoke-Checked 'git.exe' @('-C',$Repo,'archive','--format=zip',"--output=$Zip",'origin/main','HyperFame/Desktop')
    Expand-Archive -LiteralPath $Zip -DestinationPath $Stage
    $Staged = Join-Path $Stage 'HyperFame\Desktop'
    $Scripts = Join-Path $Staged 'scripts'
    if (-not (Test-Path -LiteralPath (Join-Path $Staged 'src\hyperfame\assets\HyperFame.ico'))) {
        throw 'Downloaded Desktop is missing its bundled HyperFame icon.'
    }
    foreach ($name in @('install-desktop.ps1','update-desktop.ps1','uninstall-desktop.ps1','launcher.pyw','setup-advanced.ps1','setup-readiness.ps1','setup-tunnel.ps1','cleanup-desktop.ps1')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Scripts $name))) {
            throw "Downloaded Desktop is incomplete: $name"
        }
    }
    $ProfileFile = Join-Path $Data 'desktop-profile.txt'
    $Profile = 'advanced'
    if ($Base) { $Profile = 'base' }
    elseif ($Update -and (Test-Path -LiteralPath $ProfileFile)) {
        $saved = (Get-Content -LiteralPath $ProfileFile -Raw).Trim()
        if ($saved -eq 'base') { $Profile = 'base' }
    }
    $Requirement = Join-Path $Staged "requirements\$Profile.txt"
    if (-not (Test-Path -LiteralPath $Requirement)) { throw 'Missing requirements file.' }
    $Fingerprint = Join-Path $Data 'desktop-requirements-v2.txt'
    $Signature = $Profile + "`n" + ((Get-ChildItem -LiteralPath (Join-Path $Staged 'requirements') -Filter '*.txt' -File |
        Sort-Object Name | ForEach-Object { $_.Name + ':' + (Get-FileHash -LiteralPath $_.FullName).Hash }) -join "`n")
    $Old = if (Test-Path -LiteralPath $Fingerprint) { (Get-Content -LiteralPath $Fingerprint -Raw).Trim() } else { '' }
    $Recovery = Join-Path $Backups ('setup-' + (Get-Date -Format 'yyyyMMdd-HHmmssfff') + '-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Recovery | Out-Null
    $Backup = Join-Path $Recovery 'Desktop'
    $VenvBackup = Join-Path $Recovery 'venv'
    $Preflight = 'import sys; sys.path.insert(0,sys.argv[1]); import hyperfame.app'
    $Reuse = $false
    if ($Old -eq $Signature.Trim() -and (Test-Path -LiteralPath $Python) -and (Test-Path -LiteralPath $PythonW)) {
        try {
            Invoke-Checked $Python @('-m','pip','check')
            Invoke-Checked $Python @('-B','-c',$Preflight,(Join-Path $Staged 'src'))
            $Reuse = $true
        } catch { Write-Warning 'Existing Python environment needs repair; rebuilding it safely.' }
    }
    if (-not $Reuse) {
        # Venv launchers embed their installed paths. Move the old venv aside and
        # build at the final path; restore the exact old path on any failure.
        $BasePython = $null
        if (Test-Path -LiteralPath $Python) {
            try {
                $candidate = & $Python -c 'import sys; print(sys._base_executable)'
                if ($LASTEXITCODE -eq 0 -and $candidate -and (Test-Path -LiteralPath $candidate)) {
                    $BasePython = $candidate
                }
            } catch { }
        }
        if (-not $BasePython) {
            $systemPython = Get-Command python.exe -ErrorAction SilentlyContinue
            if ($systemPython -and $systemPython.Source -notmatch '\\WindowsApps\\') {
                try {
                    & $systemPython.Source -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'
                    if ($LASTEXITCODE -eq 0) { $BasePython = $systemPython.Source }
                } catch { }
            }
        }
        if (-not $BasePython) {
            Install-Prerequisite 'py.exe' 'Python.Python.3.12'
            Invoke-Checked 'py.exe' @('-3','-c','import sys; assert sys.version_info >= (3,10)')
        }
        if (Test-Path -LiteralPath $Venv) {
            Move-Item -LiteralPath $Venv -Destination $VenvBackup
            $MovedVenv = $true
        }
        $CreatedVenv = $true
        if ($BasePython) { Invoke-Checked $BasePython @('-m','venv',$Venv) }
        else { Invoke-Checked 'py.exe' @('-3','-m','venv',$Venv) }
        Invoke-Checked $Python @('-m','pip','install','--disable-pip-version-check','-r',$Requirement)
    }
    Invoke-Checked $Python @('-m','pip','check')
    if ($Profile -eq 'advanced') {
        . (Join-Path $Scripts 'setup-advanced.ps1')
        Install-HyperFameAdvancedDependencies -Root $Root -Repo $Repo -Stage $Stage -Python $Python
    }
    Invoke-Checked $Python @('-B','-c',$Preflight,(Join-Path $Staged 'src'))
    # Install the creative library for both base and advanced profiles.
    $assetInstaller = 'import sys; sys.path.insert(0,sys.argv[1]); from hyperfame.modules.creative_assets.install_assets import main; main()'
    $assetJson = & $Python -B -c $assetInstaller (Join-Path $Staged 'src')
    if ($LASTEXITCODE -ne 0) { throw 'Creative Assets download or verification failed.' }
    $assetInventory = ($assetJson -join [Environment]::NewLine) | ConvertFrom-Json
    Write-Host "Creative Assets verified: $($assetInventory.counts.sounds) sounds, $($assetInventory.counts.font_families) font families, $($assetInventory.counts.overlays) overlays."
    Invoke-Checked 'ffmpeg.exe' @('-version')
    Invoke-Checked 'ffprobe.exe' @('-version')
    . (Join-Path $Scripts 'setup-readiness.ps1')
    $Readiness = Test-HyperFameReadiness -Root $Root -Stage $Stage -Python $Python -Profile $Profile
    $Readiness | Add-Member -NotePropertyName creative_assets -NotePropertyValue $assetInventory
    $TunnelBinary = $null
    if ($Profile -eq 'advanced') {
        try {
            . (Join-Path $Scripts 'setup-tunnel.ps1')
            $TunnelBinary = Install-HyperFameTunnel -Root $Root -Stage $Stage
        } catch {
            $warning = "Tunnel-client readiness: $($_.Exception.Message)"
            Write-Warning $warning
            $Readiness.warnings += $warning
        }
    }
    $Readiness | Add-Member -NotePropertyName tunnel_client -NotePropertyValue ([bool]$TunnelBinary)
    $Readiness | Add-Member -NotePropertyName tunnel_client_path -NotePropertyValue $TunnelBinary

        # Keep the optional initialized vendor checkout, including its Git metadata.
        $OldVendor = Join-Path $Target 'vendor\HyperFrames'
        if (Test-Path -LiteralPath $OldVendor) {
            $NewVendor = Join-Path $Staged 'vendor\HyperFrames'
            if (Test-Path -LiteralPath $NewVendor) {
                if (Get-ChildItem -LiteralPath $NewVendor -Force) { throw 'Staged vendor directory is not empty.' }
                Remove-Item -LiteralPath $NewVendor
            }
            New-Item -ItemType Directory -Force -Path (Split-Path $NewVendor) | Out-Null
            Copy-Item -LiteralPath $OldVendor -Destination $NewVendor -Recurse -Force
        }
        Assert-StudioClosed
        if (Test-Path -LiteralPath $Target) {
            Move-Item -LiteralPath $Target -Destination $Backup
            $MovedOld = $true
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $Target) | Out-Null
        Move-Item -LiteralPath $Staged -Destination $Target
        $MovedNew = $true
        Invoke-Checked $Python @('-B','-c',$Preflight,(Join-Path $Target 'src'))
    $InstalledScripts = Join-Path $Target 'scripts'
    $DesktopFolder = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $DesktopFolder) { throw 'Windows Desktop folder is unavailable.' }
    $ShortcutPaths = @((Join-Path $DesktopFolder 'HyperFame Studio.lnk'))
    if ($StartMenu) { $ShortcutPaths += (Join-Path ([Environment]::GetFolderPath('Programs')) 'HyperFame Studio.lnk') }
    $Active = Join-Path $Root 'runtime\hyperframes-cli\active.txt'
    $StateFiles = @($Fingerprint,$ProfileFile,$Active,(Join-Path $Data 'chrome-path.txt'),(Join-Path $Data 'chromedriver-path.txt'),
        (Join-Path $Data 'readiness.json'),(Join-Path $Data 'mcp-client.example.json'),
        (Join-Path $Data 'mcp-powershell-client.example.json'),(Join-Path $Root 'launch.pyw')) +
        @('install-desktop.ps1','update-desktop.ps1','uninstall-desktop.ps1','cleanup-desktop.ps1' | ForEach-Object { Join-Path $Root $_ }) + $ShortcutPaths
    $StateBackup = Join-Path $Recovery 'state'
    New-Item -ItemType Directory -Path $StateBackup | Out-Null
    foreach ($path in $StateFiles) {
        $snapshot = Join-Path $StateBackup ([string]$FileSnapshots.Count)
        $existed = Test-Path -LiteralPath $path
        if ($existed) { Copy-Item -LiteralPath $path -Destination $snapshot -Force }
        $FileSnapshots += [pscustomobject]@{Path=$path;Backup=$snapshot;Existed=$existed}
    }
    # Publish only after source and runtime preflight have succeeded.
    Copy-Item -LiteralPath (Join-Path $InstalledScripts 'launcher.pyw') -Destination (Join-Path $Root 'launch.pyw') -Force
    foreach ($name in @('install-desktop.ps1','update-desktop.ps1','uninstall-desktop.ps1','cleanup-desktop.ps1')) {
        Copy-Item -LiteralPath (Join-Path $InstalledScripts $name) -Destination (Join-Path $Root $name) -Force
    }
    Set-Content -LiteralPath $Fingerprint -Value $Signature -Encoding UTF8
    Set-Content -LiteralPath $ProfileFile -Value $Profile -Encoding ASCII
    $PendingActive = Join-Path $Stage 'hyperframes-active.txt'
    if (Test-Path -LiteralPath $PendingActive) { Copy-Item -LiteralPath $PendingActive -Destination $Active -Force }
    if ($Readiness.chrome_path) {
        Set-Content -LiteralPath (Join-Path $Data 'chrome-path.txt') -Value $Readiness.chrome_path -Encoding UTF8
    } elseif (Test-Path -LiteralPath (Join-Path $Data 'chrome-path.txt')) {
        Remove-Item -LiteralPath (Join-Path $Data 'chrome-path.txt')
    }
    if ($Readiness.chromedriver_path) {
        Set-Content -LiteralPath (Join-Path $Data 'chromedriver-path.txt') -Value $Readiness.chromedriver_path -Encoding UTF8
    } elseif (Test-Path -LiteralPath (Join-Path $Data 'chromedriver-path.txt')) {
        Remove-Item -LiteralPath (Join-Path $Data 'chromedriver-path.txt')
    }
    $Readiness | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Data 'readiness.json') -Encoding UTF8
    if ($Profile -eq 'advanced') { Write-HyperFameMcpExamples -Root $Root -Target $Target -Python $Python }
    foreach ($path in $ShortcutPaths) { New-StudioShortcut $path }

    Write-Host 'HyperFame Studio is ready. Launch it from the Desktop shortcut.' -ForegroundColor Green
    if ($MovedOld) { Write-Host "Previous Desktop preserved: $Backup" }
    Write-Host "Setup log: $Log"
} catch {
    $ExitCode = 1
    $Failure = $_.Exception.Message
    foreach ($snapshot in $FileSnapshots) {
        try {
            if ($snapshot.Existed) { Copy-Item -LiteralPath $snapshot.Backup -Destination $snapshot.Path -Force }
            elseif (Test-Path -LiteralPath $snapshot.Path) { Remove-Item -LiteralPath $snapshot.Path -Force }
        } catch { $RollbackErrors += $_.Exception.Message }
    }
    try {
        if ($MovedNew) { Move-Item -LiteralPath $Target -Destination (Join-Path $Recovery 'failed-Desktop') }
        if ($MovedOld) { Move-Item -LiteralPath $Backup -Destination $Target }
    } catch { $RollbackErrors += $_.Exception.Message }
    try {
        if ($CreatedVenv -and (Test-Path -LiteralPath $Venv)) {
            Move-Item -LiteralPath $Venv -Destination (Join-Path $Recovery 'failed-venv')
        }
        if ($MovedVenv) { Move-Item -LiteralPath $VenvBackup -Destination $Venv }
    } catch { $RollbackErrors += $_.Exception.Message }
    Write-Host "HyperFame setup failed: $Failure" -ForegroundColor Red
    if ($RollbackErrors) { Write-Warning "Recovery incomplete; preserved files at $Recovery. $($RollbackErrors -join '; ')" }
    elseif ($Recovery) { Write-Host "Previous source, runtime and state restored; diagnostics at $Recovery." }
    Write-Host 'Your project and settings folders were not removed. Check data\logs.'
} finally {
    if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue }
    if ($Transcript) { Stop-Transcript | Out-Null }
    if ($Locked) { $Mutex.ReleaseMutex() }
    $Mutex.Dispose()
}
exit $ExitCode
