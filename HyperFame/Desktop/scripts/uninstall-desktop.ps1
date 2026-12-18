# Remove Desktop launch/runtime while preserving the checkout, projects and settings.
[CmdletBinding(SupportsShouldProcess=$true)]
param()
$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:LOCALAPPDATA 'HyperFame'
$Target = Join-Path $Root 'app\HyperFame\Desktop'
$Runtime = Join-Path $Root 'runtime'
$Python = Join-Path $Runtime '.venv\Scripts\python.exe'
$PythonW = Join-Path $Runtime '.venv\Scripts\pythonw.exe'
$Mutex = New-Object System.Threading.Mutex($false, 'Local\HyperFameDesktopMaintenance')
$Locked = $false
try {
    try { $Locked = $Mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $Locked = $true }
    if (-not $Locked) { throw 'Close HyperFame and stop setup before uninstalling.' }
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.ExecutablePath -and
            ($_.ExecutablePath -ieq $Python -or $_.ExecutablePath -ieq $PythonW) }
    if ($running) { throw 'Close HyperFame and its jobs before uninstalling.' }
    if (-not $PSCmdlet.ShouldProcess($Root,'Uninstall Desktop; preserve projects, settings and other products')) { return }
    $Backup = Join-Path $Root ('backups\uninstall-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $Backup | Out-Null
    if (Test-Path -LiteralPath $Target) { Move-Item -LiteralPath $Target -Destination (Join-Path $Backup 'Desktop') }
    if (Test-Path -LiteralPath $Runtime) { Move-Item -LiteralPath $Runtime -Destination (Join-Path $Backup 'runtime') }
    foreach ($name in @('desktop-requirements-v2.txt','chrome-path.txt','chromedriver-path.txt','readiness.json')) {
        $state = Join-Path (Join-Path $Root 'data') $name
        if (Test-Path -LiteralPath $state) { Move-Item -LiteralPath $state -Destination (Join-Path $Backup $name) }
    }
    $Folders = @([Environment]::GetFolderPath('DesktopDirectory'),[Environment]::GetFolderPath('Programs'))
    foreach ($folder in $Folders) {
        if (-not $folder) { continue }
        $Shortcut = Join-Path $folder 'HyperFame Studio.lnk'
        if (Test-Path -LiteralPath $Shortcut) {
            $link = (New-Object -ComObject WScript.Shell).CreateShortcut($Shortcut)
            if ($link.TargetPath -ieq $PythonW) { Remove-Item -LiteralPath $Shortcut }
        }
    }
    # Leave recovery scripts and Git metadata intact; user data is never deleted.
    Write-Host "Desktop uninstalled. Recovery files: $Backup"
    Write-Host 'Projects, data, Roaming AppData settings, and other products preserved.'
} finally {
    if ($Locked) { $Mutex.ReleaseMutex() }
    $Mutex.Dispose()
}
