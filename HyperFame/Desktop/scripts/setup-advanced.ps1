# Dot-sourced by the Desktop installer after the source archive is staged.
# All managed tools live outside the Git checkout; no global npm install.
function Get-CompatibleNode {
    param([string]$Root)
    $managed = Join-Path $Root 'runtime\node'
    $candidates = @((Join-Path $managed 'node.exe'))
    $existing = Get-Command node.exe -ErrorAction SilentlyContinue
    if ($existing) { $candidates += $existing.Source }
    foreach ($candidate in $candidates) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $npm = Join-Path (Split-Path $candidate) 'npm.cmd'
        if (-not (Test-Path -LiteralPath $npm)) { continue }
        $v = (& $candidate --version | Select-Object -Last 1)
        if ($LASTEXITCODE -eq 0 -and $v -match '^v(\d+\.\d+\.\d+)$' -and
            [version]($Matches[1]) -ge [version]'22.19.0') { return $candidate }
    }
    return $null
}

function Install-CompatibleNode {
    param([string]$Root,[string]$Stage)
    $node = Get-CompatibleNode $Root
    if ($node) { return $node }
    $destination = Join-Path $Root 'runtime\node'
    if (Test-Path -LiteralPath $destination) {
        throw "Managed Node installation is invalid at $destination. Move that directory aside and retry."
    }
    # Official Node 22 LTS portable distribution; works without an elevated MSI.
    $architecture = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    switch ($architecture) {
        'AMD64' { $arch = 'x64' }
        'ARM64' { $arch = 'arm64' }
        default { throw "Unsupported Node architecture: $architecture" }
    }
    $releases = Invoke-RestMethod -Uri 'https://nodejs.org/dist/index.json'
    $release = $releases | Where-Object {
        $_.lts -and $_.version -match '^v22\.\d+\.\d+$' -and
        [version]($_.version.Substring(1)) -ge [version]'22.19.0' -and
        $_.files -contains "win-$arch-zip"
    } | Sort-Object { [version]($_.version.Substring(1)) } -Descending | Select-Object -First 1
    if (-not $release) { throw 'No suitable official Node.js LTS release was found.' }
    $version = $release.version
    $folder = "node-$version-win-$arch"
    $zip = "$folder.zip"
    $uri = "https://nodejs.org/dist/$version"
    $download = Join-Path $Stage $zip
    Write-Host "Installing Node.js $version ($arch)..."
    Invoke-WebRequest -UseBasicParsing -Uri "$uri/$zip" -OutFile $download
    $checksums = (Invoke-WebRequest -UseBasicParsing -Uri "$uri/SHASUMS256.txt").Content
    $pattern = '^(?<hash>[0-9a-fA-F]{64})\s+\*?' + [regex]::Escape($zip) + '\s*$'
    $line = $checksums -split '\r?\n' | Where-Object { $_ -match $pattern } | Select-Object -First 1
    if (-not $line -or $line -notmatch $pattern) { throw 'Node.js checksum was not published.' }
    $expected = $Matches.hash
    if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ine $expected) {
        throw 'Node.js archive checksum mismatch.'
    }
    Expand-Archive -LiteralPath $download -DestinationPath $Stage
    $extracted = Join-Path $Stage $folder
    Invoke-Checked (Join-Path $extracted 'node.exe') @('--version') | Out-Host
    Invoke-Checked (Join-Path $extracted 'npm.cmd') @('--version') | Out-Host
    Move-Item -LiteralPath $extracted -Destination $destination
    return (Join-Path $destination 'node.exe')
}

function Checkout-HyperFramesReference {
    param([string]$SourceStage)
    # The published npm CLI is the runtime. This checkout is reference source,
    # so LFS example/media pointer files are sufficient. Explicit per-command
    # overrides also work when Git LFS is configured globally but not installed.
    # Upstream test fixtures have deeply nested paths. Enable long paths only
    # in this managed Git checkout, not globally on the user's PC.
    Invoke-Checked 'git.exe' @('-C',$SourceStage,'config','--local','core.longpaths','true')
    Invoke-Checked 'git.exe' @('-C',$SourceStage,'-c','filter.lfs.process=',
        '-c','filter.lfs.smudge=','-c','filter.lfs.clean=','-c','filter.lfs.required=false',
        'checkout','--detach','FETCH_HEAD')
}

function Install-HyperFameAdvancedDependencies {
    param([string]$Root,[string]$Repo,[string]$Stage,[string]$Python)
    # Avoid optional telemetry or sign-in; all operations are local prerequisites.
    $env:HYPERFRAMES_NO_TELEMETRY = '1'
    $env:DO_NOT_TRACK = '1'
    $node = Install-CompatibleNode $Root $Stage
    $npm = Join-Path (Split-Path $node) 'npm.cmd'
    $env:Path = (Split-Path $node) + ';' + $env:Path
    Invoke-Checked $node @('--version')
    Invoke-Checked $npm @('--version')

    # Preserve the product checkout and existing vendor modifications. Download
    # the exact gitlink revision into a versioned, managed source cache instead.
    $tree = & git.exe -C $Repo ls-tree origin/main -- HyperFame/Desktop/vendor/HyperFrames
    if ($LASTEXITCODE -ne 0 -or $tree -notmatch '^160000 commit ([a-f0-9]{40})\s') {
        throw 'The HyperFrames source revision is not pinned in origin/main.'
    }
    $pin = $Matches[1]
    $sourceRoot = Join-Path $Root 'runtime\hyperframes-source'
    $source = Join-Path $sourceRoot $pin
    if (-not (Test-Path -LiteralPath $source)) {
        New-Item -ItemType Directory -Force -Path $sourceRoot | Out-Null
        $sourceStage = Join-Path $Stage 'hyperframes-source'
        Invoke-Checked 'git.exe' @('init',$sourceStage)
        Invoke-Checked 'git.exe' @('-C',$sourceStage,'remote','add','origin','https://github.com/heygen-com/hyperframes.git')
        Invoke-Checked 'git.exe' @('-C',$sourceStage,'fetch','--depth=1','origin',$pin)
        Checkout-HyperFramesReference -SourceStage $sourceStage
        Move-Item -LiteralPath $sourceStage -Destination $source
    }
    $actual = & git.exe -C $source rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $actual -ne $pin) { throw "Invalid cached HyperFrames source: $source" }
    $manifestJson = & git.exe -C $source show 'HEAD:packages/cli/package.json'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read pinned upstream CLI manifest.' }
    $manifest = ($manifestJson -join [Environment]::NewLine) | ConvertFrom-Json
    $version = $manifest.version
    if ($version -notmatch '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') { throw 'Invalid upstream HyperFrames CLI version.' }
    $cliRoot = Join-Path $Root 'runtime\hyperframes-cli'
    $prefix = Join-Path $cliRoot $version
    $package = Join-Path $prefix 'node_modules\hyperframes\package.json'
    $cli = Join-Path $prefix 'node_modules\hyperframes\bin\hyperframes.mjs'
    $installedVersion = if (Test-Path -LiteralPath $package) {
        (Get-Content -LiteralPath $package -Raw | ConvertFrom-Json).version
    } else { '' }
    if ($installedVersion -ne $version -or -not (Test-Path -LiteralPath $cli)) {
        New-Item -ItemType Directory -Force -Path $prefix | Out-Null
        Write-Host "Installing official HyperFrames CLI $version and npm runtime dependencies..."
        Invoke-Checked $npm @('install','--prefix',$prefix,'--registry','https://registry.npmjs.org',
            '--save-exact','--no-audit','--no-fund',"hyperframes@$version")
    }
    if (-not (Test-Path -LiteralPath $cli)) { throw 'HyperFrames npm CLI entry point is missing.' }
    $installedVersion = (Get-Content -LiteralPath $package -Raw | ConvertFrom-Json).version
    if ($installedVersion -ne $version) { throw 'HyperFrames npm version mismatch.' }
    Invoke-Checked $node @($cli,'--version')
    # The HyperFrames renderer needs its own pinned Chrome, independent of Playwright.
    Invoke-Checked $node @($cli,'browser','ensure')
    Invoke-Checked $Python @('-m','playwright','install','chromium')
    Invoke-Checked $Python @('-c','import mcp, playwright, pyautogui')
    # Only select this CLI once every prerequisite has been successfully verified.
    Set-Content -LiteralPath (Join-Path $Stage 'hyperframes-active.txt') -Value $version -Encoding ASCII
    Write-Host "HyperFrames $version ready (source $pin)."
}
