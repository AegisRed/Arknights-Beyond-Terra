[CmdletBinding(SupportsShouldProcess)]
param([string] $UserDirectory, [switch] $Unified)

$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot '..\tools\build.py'
$options = @('uninstall')
if ($Unified) { $options += '--unified' }
if ($UserDirectory) { $options += @('--user-dir', $UserDirectory) }
if ($WhatIfPreference) { $options += '--dry-run' }
elseif (-not $PSCmdlet.ShouldProcess('Arknights: Beyond Terra', 'Archive local mod')) { return }
& python $tool @options
if ($LASTEXITCODE -ne 0) { throw "ABT uninstall failed ($LASTEXITCODE)." }
