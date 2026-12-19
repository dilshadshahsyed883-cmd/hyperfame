# Dot-sourced setup diagnostics. Core rendering must work; optional features
# are reported independently so missing GPU hardware/OCR never blocks Studio.
function Find-Tesseract {
    $command = Get-Command tesseract.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $directories = @((Join-Path $env:LOCALAPPDATA 'Programs\Tesseract-OCR'))
    foreach ($programRoot in @($env:ProgramFiles, $env:ProgramW6432, ${env:ProgramFiles(x86)})) {
        if ($programRoot) { $directories += (Join-Path $programRoot 'Tesseract-OCR') }
    }
    foreach ($directory in $directories) {
        $exe = Join-Path $directory 'tesseract.exe'
        if (Test-Path -LiteralPath $exe) { return $exe }
    }
    return $null
}

function Get-TesseractInstallArguments {
    return @('install','--id','UB-Mannheim.TesseractOCR','--exact','--source','winget',
        '--silent','--accept-package-agreements','--accept-source-agreements','--disable-interactivity')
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
        image_browser=$false; chrome_path=$null; chromedriver_path=$null; ocr=$false; ocr_path=$null; mcp=$false; warnings=@()
    }
    if ($Profile -eq 'advanced') {
        $readiness.hyperframes = Test-Path -LiteralPath (Join-Path $Stage 'hyperframes-active.txt')
        $readiness.mcp = $true # Both transport imports checked by setup-advanced.
        try {
            # Chrome for Testing and ChromeDriver must be a matching pair.
            # Do not reuse a stale driver preinstalled on the system PATH.
            $smoke = @'
import json
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.selenium_manager import SeleniumManager
paths = SeleniumManager().binary_paths([
    "--browser", "chrome", "--browser-version", "stable",
    "--skip-driver-in-path", "--skip-browser-in-path",
])
browser = paths["browser_path"]
driver_path = paths["driver_path"]
assert Path(browser).is_file() and Path(driver_path).is_file()
options = webdriver.ChromeOptions()
options.binary_location = browser
options.add_argument("--headless=new")
options.add_argument("--no-first-run")
driver = webdriver.Chrome(service=Service(executable_path=driver_path), options=options)
try:
    driver.get("about:blank")
finally:
    driver.quit()
print(json.dumps({"browser_path": browser, "driver_path": driver_path}))
'@
            $env:SE_AVOID_STATS = 'true'
            $smokePath = Join-Path $Stage 'selenium-smoke.py'
            [IO.File]::WriteAllText($smokePath,$smoke)
            $output = & $Python $smokePath
            if ($LASTEXITCODE -ne 0) { throw 'Selenium Chrome/driver smoke test failed.' }
            $pair = ($output -join [Environment]::NewLine) | ConvertFrom-Json
            $readiness.chrome_path = $pair.browser_path
            $readiness.chromedriver_path = $pair.driver_path
            $readiness.image_browser = $true
        } catch {
            $readiness.warnings += "Image Downloader browser readiness: $($_.Exception.Message)"
        }
        try {
            $ocr = Find-Tesseract
            if (-not $ocr -and (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
                # Let WinGet select the package's supported scope. Forcing user
                # scope rejects installers that don't declare user support.
                # Windows may request normal administrator approval; do not
                # bypass that prompt or security policy.
                Write-Host 'Installing Tesseract OCR (Windows may request administrator approval)...'
                Invoke-Checked 'winget.exe' (Get-TesseractInstallArguments) | Out-Host
                Refresh-Path
                $ocr = Find-Tesseract
            }
            if (-not $ocr) { throw 'Tesseract OCR is unavailable; install it with WinGet and retry.' }
            Invoke-Checked $ocr @('--version') | Out-Host
            $languages = @(Invoke-Checked $ocr @('--list-langs'))
            if (-not ($languages | Where-Object { $_.Trim() -eq 'eng' })) {
                throw 'Tesseract English language data is missing; repair the OCR installation.'
            }
            $readiness.ocr_path = $ocr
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
