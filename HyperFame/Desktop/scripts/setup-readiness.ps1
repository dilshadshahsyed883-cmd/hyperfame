# Dot-sourced setup diagnostics. Core rendering must work; optional features
# are reported independently so missing GPU hardware/OCR never blocks Studio.
function Find-Tesseract {
    $command = Get-Command tesseract.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $directories = @((Join-Path $env:LOCALAPPDATA 'Programs\Tesseract-OCR'))
    if ($env:ProgramFiles) { $directories += (Join-Path $env:ProgramFiles 'Tesseract-OCR') }
    foreach ($directory in $directories) {
        $exe = Join-Path $directory 'tesseract.exe'
        if (Test-Path -LiteralPath $exe) { return $exe }
    }
    return $null
}

function Test-HyperFameReadiness {
    param([string]$Root,[string]$Stage,[string]$Python,[string]$Profile)
    $probe = @('-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=black:s=64x64:r=1',
        '-frames:v','1','-c:v','libx264','-f','null','-')
    Invoke-Checked 'ffmpeg.exe' $probe | Out-Host
    $nvenc = $false
    try {
        & ffmpeg.exe -hide_banner -loglevel error -f lavfi -i 'color=c=black:s=128x128:r=1' -frames:v 1 -c:v h264_nvenc -f null - 2>$null
        $nvenc = ($LASTEXITCODE -eq 0)
    } catch { $nvenc = $false }
    $readiness = [ordered]@{
        profile=$Profile; checked_utc=[DateTime]::UtcNow.ToString('o');
        ffmpeg_cpu=$true; nvenc=$nvenc; hyperframes=$false;
        image_browser=$false; chrome_path=$null; ocr=$false; mcp=$false; warnings=@()
    }
    if ($Profile -eq 'advanced') {
        $readiness.hyperframes = Test-Path -LiteralPath (Join-Path $Stage 'hyperframes-active.txt')
        $readiness.mcp = $true # Both transport imports checked by setup-advanced.
        try {
            # Reuse the Playwright Chromium installed by the advanced setup.
            # Selenium Manager resolves a matching ChromeDriver.
            $browser = & $Python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()'
            if ($LASTEXITCODE -ne 0 -or -not $browser -or -not (Test-Path -LiteralPath $browser)) {
                throw 'Playwright Chromium executable is unavailable.'
            }
            $readiness.chrome_path = $browser
            $smoke = @'
from selenium import webdriver
import sys
options = webdriver.ChromeOptions()
options.binary_location = sys.argv[1]
options.add_argument("--headless=new")
options.add_argument("--no-first-run")
driver = webdriver.Chrome(options=options)
try:
    driver.get("about:blank")
finally:
    driver.quit()
'@
            $smokePath = Join-Path $Stage 'selenium-smoke.py'
            [IO.File]::WriteAllText($smokePath,$smoke)
            Invoke-Checked $Python @($smokePath,$browser) | Out-Host
            $readiness.image_browser = $true
        } catch {
            $readiness.warnings += "Image Downloader browser readiness: $($_.Exception.Message)"
        }
        try {
            $ocr = Find-Tesseract
            if (-not $ocr -and (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
                # No requested elevation; OCR is optional if the package does
                # not support a per-user install on this Windows machine.
                Invoke-Checked 'winget.exe' @('install','--id','UB-Mannheim.TesseractOCR','--exact','--source','winget',
                    '--scope','user','--accept-package-agreements','--accept-source-agreements','--disable-interactivity') | Out-Host
                Refresh-Path
                $ocr = Find-Tesseract
            }
            if (-not $ocr) { throw 'Install Tesseract OCR separately if required.' }
            Invoke-Checked $ocr @('--version') | Out-Host
            $readiness.ocr = $true
        } catch { $readiness.warnings += "OCR readiness: $($_.Exception.Message)" }
    }
    if (-not $nvenc) { $readiness.warnings += 'NVENC unavailable on this PC; CPU rendering works. Remote GPU Worker is configured separately.' }
    foreach ($warning in $readiness.warnings) { Write-Warning $warning }
    return [pscustomobject]$readiness
}

function Write-HyperFameMcpExamples {
    param([string]$Root,[string]$Target,[string]$Python)
    # Portable stdio templates only. Never modify clients, credentials or expose
    # a remote server automatically. The client owner chooses whether to import.
    $headless = @{mcpServers=@{'hyperfame-headless'=@{
        command=$Python; args=@('-m','hyperfame.modules.headless_mcp')
        env=@{PYTHONPATH=(Join-Path $Target 'src');HYPERFRAMES_NO_TELEMETRY='1';DO_NOT_TRACK='1'}
    }}}
    $powershell = @{mcpServers=@{'hyperfame-powershell'=@{
        command=$Python; args=@('-m','hyperfame.modules.ai_video_studio.powershell_mcp')
        env=@{PYTHONPATH=(Join-Path $Target 'src')}
    }}}
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText((Join-Path $Root 'data\mcp-client.example.json'),($headless | ConvertTo-Json -Depth 8),$utf8)
    [IO.File]::WriteAllText((Join-Path $Root 'data\mcp-powershell-client.example.json'),($powershell | ConvertTo-Json -Depth 8),$utf8)
}
