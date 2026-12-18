# Review stale setup backups and engine caches before removing anything.
[CmdletBinding(SupportsShouldProcess=$true,ConfirmImpact='High')]
param([switch]$Apply,[switch]$IncludeBackups,[ValidateRange(1,100)][int]$Keep=3,
      [ValidateRange(1,3650)][int]$MinAgeDays=30)
$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:LOCALAPPDATA 'HyperFame'
$Mutex = New-Object System.Threading.Mutex($false, 'Local\HyperFameDesktopMaintenance')
$Locked = $false
try {
    try { $Locked = $Mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $Locked = $true }
    if (-not $Locked) { throw 'Close HyperFame and all setup jobs first.' }
    $Cutoff = (Get-Date).AddDays(-$MinAgeDays)
    $Candidates = @()
    $cliRoot = Join-Path $Root 'runtime\hyperframes-cli'
    $marker = Join-Path $cliRoot 'active.txt'
    if (Test-Path -LiteralPath $marker) {
        $active = (Get-Content -LiteralPath $marker -Raw).Trim()
        if ($active -match '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') {
            $Candidates += @(Get-ChildItem -LiteralPath $cliRoot -Directory |
                Where-Object { $_.Name -match '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$' -and $_.Name -ne $active } |
                Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep |
                Where-Object { $_.LastWriteTime -lt $Cutoff })
        }
    }
    $backupRoot = Join-Path $Root 'backups'
    if ($IncludeBackups -and (Test-Path -LiteralPath $backupRoot)) {
        # Uninstall backups are never candidates. Setup backups may contain local
        # edits; they require the explicit IncludeBackups switch and confirmation.
        $Candidates += @(Get-ChildItem -LiteralPath $backupRoot -Directory |
            Where-Object { $_.Name -match '^(setup|Desktop)-\d{8}-\d{9}-[a-f0-9]{32}$' } |
            Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep |
            Where-Object { $_.LastWriteTime -lt $Cutoff })
    }
    foreach ($item in $Candidates) {
        # Skip junctions/reparse points anywhere in the candidate.
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Get-ChildItem -LiteralPath $item.FullName -Recurse -Force -ErrorAction Stop |
                Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint } | Select-Object -First 1)) {
            Write-Warning "Skipped reparse point: $($item.FullName)"
            continue
        }
        Write-Host "Cleanup candidate: $($item.FullName)"
        if ($Apply -and $PSCmdlet.ShouldProcess($item.FullName,'Permanently remove old HyperFame cache/backup')) {
            Remove-Item -LiteralPath $item.FullName -Recurse -Force
        }
    }
    if (-not $Apply) { Write-Host 'Preview only. Use -Apply to request cleanup; backups require -IncludeBackups.' }
} finally {
    if ($Locked) { $Mutex.ReleaseMutex() }
    $Mutex.Dispose()
}
