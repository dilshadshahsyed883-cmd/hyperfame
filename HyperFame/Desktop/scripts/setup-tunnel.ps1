# Install the official full tunnel-client release without starting any tunnel.
# The full ZIP contains the companion binary and upstream license notices.
function Test-PinnedTunnelVersion {
    param([string]$Binary)
    if (-not (Test-Path -LiteralPath $Binary -PathType Leaf)) { return $false }
    try {
        $version = (& $Binary --version | Select-Object -Last 1)
        return ($LASTEXITCODE -eq 0 -and $version -match '^v?0\.0\.21(?:\s|\+|$)')
    } catch { return $false }
}

function Get-TunnelReleaseChecksum {
    param([string]$ChecksumFile,[string]$Archive)
    # Read from disk as UTF-8: Windows PowerShell may expose an
    # application/octet-stream HTTP response as byte[] instead of text.
    $pattern = '^(?<hash>[0-9A-Fa-f]{64})\s+\*?' + [regex]::Escape($Archive) + '\s*$'
    $lines = @(Get-Content -LiteralPath $ChecksumFile -Encoding UTF8 | Where-Object { $_ -match $pattern })
    if ($lines.Count -ne 1 -or $lines[0] -notmatch $pattern) {
        throw 'Official tunnel-client archive checksum is missing or ambiguous.'
    }
    return $Matches.hash
}

function Install-HyperFameTunnel {
    param([string]$Root,[string]$Stage)
    $version = 'v0.0.21'
    $architecture = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    switch ($architecture) {
        'AMD64' { $arch = 'amd64' }
        'ARM64' { $arch = 'arm64' }
        default { throw "Unsupported tunnel-client architecture: $architecture" }
    }
    $tunnelRoot = Join-Path $env:LOCALAPPDATA 'ConcatTunnel'
    $destination = Join-Path $tunnelRoot $version
    $binary = Join-Path $destination 'tunnel-client.exe'
    $companion = Join-Path $destination 'cloudflared.exe'
    $receiptPath = Join-Path $Root 'data\tunnel-release.json'
    # Reuse a previously verified installation; do not download on every update.
    if ((Test-Path -LiteralPath $receiptPath) -and
        (Test-Path -LiteralPath $binary -PathType Leaf) -and
        (Test-Path -LiteralPath $companion -PathType Leaf)) {
        try {
            $receipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
            if ($receipt.version -eq $version -and $receipt.architecture -eq $arch -and
                $receipt.binary_sha256 -eq (Get-FileHash -LiteralPath $binary -Algorithm SHA256).Hash -and
                $receipt.companion_sha256 -eq (Get-FileHash -LiteralPath $companion -Algorithm SHA256).Hash -and
                (Test-PinnedTunnelVersion $binary)) {
                return $binary
            }
        } catch { Write-Warning 'Existing tunnel-client receipt could not be verified.' }
    }

    $archive = "tunnel-client-$version-windows-$arch.zip"
    $base = "https://github.com/openai/tunnel-client/releases/download/$version"
    $zip = Join-Path $Stage $archive
    Write-Host "Downloading official OpenAI tunnel-client $version ($arch)..."
    Invoke-WebRequest -UseBasicParsing -Uri "$base/$archive" -OutFile $zip
    $checksumFile = Join-Path $Stage 'SHA256SUMS.txt'
    Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS.txt" -OutFile $checksumFile
    $expected = Get-TunnelReleaseChecksum -ChecksumFile $checksumFile -Archive $archive
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ine $expected) {
        throw 'Tunnel-client archive checksum mismatch; not installing.'
    }
    $extracted = Join-Path $Stage 'tunnel-release'
    Expand-Archive -LiteralPath $zip -DestinationPath $extracted
    $binaries = @(Get-ChildItem -LiteralPath $extracted -Filter 'tunnel-client.exe' -File -Recurse)
    if ($binaries.Count -ne 1) { throw 'Official archive did not contain exactly one tunnel-client executable.' }
    $source = $binaries[0].Directory.FullName
    $freshBinary = $binaries[0].FullName
    $freshCompanion = Join-Path $source 'cloudflared.exe'
    if (-not (Test-Path -LiteralPath $freshCompanion -PathType Leaf)) { throw 'Tunnel companion executable missing.' }
    if (-not (Test-PinnedTunnelVersion $freshBinary)) {
        throw 'Official tunnel-client did not pass the version check. Check Windows security policy; setup will not disable it.'
    }
    $binaryHash = (Get-FileHash -LiteralPath $freshBinary -Algorithm SHA256).Hash
    $companionHash = (Get-FileHash -LiteralPath $freshCompanion -Algorithm SHA256).Hash
    $existingMatches = (Test-Path -LiteralPath $binary -PathType Leaf) -and
        (Test-Path -LiteralPath $companion -PathType Leaf) -and
        (Get-FileHash -LiteralPath $binary -Algorithm SHA256).Hash -eq $binaryHash -and
        (Get-FileHash -LiteralPath $companion -Algorithm SHA256).Hash -eq $companionHash
    if (-not $existingMatches) {
        New-Item -ItemType Directory -Force -Path $tunnelRoot | Out-Null
        $backup = $null
        if (Test-Path -LiteralPath $destination) {
            $backupRoot = Join-Path $tunnelRoot 'backups'
            New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
            $backup = Join-Path $backupRoot ($version + '-' + [guid]::NewGuid().ToString('N'))
            Move-Item -LiteralPath $destination -Destination $backup
        }
        try {
            Move-Item -LiteralPath $source -Destination $destination
            if (-not (Test-PinnedTunnelVersion $binary)) { throw 'Installed tunnel-client version verification failed.' }
        } catch {
            if (Test-Path -LiteralPath $destination) {
                Move-Item -LiteralPath $destination -Destination (Join-Path $Stage 'failed-tunnel-release')
            }
            if ($backup) { Move-Item -LiteralPath $backup -Destination $destination }
            throw
        }
    }
    [ordered]@{version=$version;architecture=$arch;archive_sha256=$expected;binary_sha256=$binaryHash;
        companion_sha256=$companionHash} | ConvertTo-Json | Set-Content -LiteralPath $receiptPath -Encoding UTF8
    Write-Host "Tunnel client installed and verified: $binary"
    return $binary
}
