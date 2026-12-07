[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)] [string] $Backup,
    [string] $UserDirectory,
    [switch] $Unified
)

$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot '..\tools\build.py'
$options = @('restore', '--backup', $Backup)
if ($Unified) { $options += '--unified' }
if ($UserDirectory) { $options += @('--user-dir', $UserDirectory) }
if ($WhatIfPreference) { $options += '--dry-run' }
elseif (-not $PSCmdlet.ShouldProcess('Arknights: Beyond Terra', 'Restore local mod backup')) { return }
& python $tool @options
if ($LASTEXITCODE -ne 0) { throw "ABT restore failed ($LASTEXITCODE)." }
