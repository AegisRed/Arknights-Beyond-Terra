[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $SteamRoot,
    [string] $GameDirectory,
    [string] $UserDirectory,
    [switch] $Unified
)

$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot '..\tools\build.py'
$options = @('install')
if ($Unified) { $options += '--unified' }
if ($SteamRoot) { $options += @('--steam-root', $SteamRoot) }
if ($GameDirectory) { $options += @('--game-dir', $GameDirectory) }
if ($UserDirectory) { $options += @('--user-dir', $UserDirectory) }
if ($WhatIfPreference) { $options += '--dry-run' }
elseif (-not $PSCmdlet.ShouldProcess('Arknights: Beyond Terra', 'Install local mod')) { return }
& python $tool @options
if ($LASTEXITCODE -ne 0) { throw "ABT installation failed ($LASTEXITCODE)." }
