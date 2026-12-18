# Stable root-level entry point; preserve the existing command and install layout.
[CmdletBinding()]
param([switch]$Base, [switch]$StartMenu)
$ErrorActionPreference = 'Stop'
$Installer = Join-Path $PSScriptRoot 'install-desktop.ps1'
if (-not (Test-Path -LiteralPath $Installer)) {
    throw 'HyperFame installer is missing. Run the first-time installer again.'
}
& $Installer -Update -Base:$Base -StartMenu:$StartMenu
exit $LASTEXITCODE
