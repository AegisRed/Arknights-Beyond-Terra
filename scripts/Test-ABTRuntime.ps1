[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $GameDirectory,
    [Parameter(Mandatory)] [string] $ProfilesDirectory,
    [ValidateSet('vanilla', 'near-future', 'candidate', 'standalone')] [string[]] $Profiles = @('vanilla', 'near-future', 'candidate', 'standalone'),
    [ValidateRange(1, 120)] [int] $TimeoutSeconds = 20
)

$ErrorActionPreference = 'Stop'
$game = (Resolve-Path -LiteralPath $GameDirectory).Path
$profilesRoot = (Resolve-Path -LiteralPath $ProfilesDirectory).Path
$exe = Join-Path $game 'stellaris.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Stellaris executable missing from $game." }

$results = foreach ($profile in $Profiles) {
    $folder = (Resolve-Path -LiteralPath (Join-Path $profilesRoot $profile)).Path
    if (-not (Test-Path -LiteralPath (Join-Path $folder 'dlc_load.json') -PathType Leaf)) {
        throw "Prepare an isolated profile before running $profile."
    }
    $stdout = Join-Path $folder 'stdout.txt'
    $stderr = Join-Path $folder 'stderr.txt'
    $userdir = $folder.Replace('\', '/')
    $process = Start-Process -FilePath $exe -WorkingDirectory $game -PassThru `
        -ArgumentList "-userdir=`"$userdir`" -debug_mode -gdpr-compliant" `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $exited = $process.WaitForExit($TimeoutSeconds * 1000)
    [PSCustomObject]@{
        Profile = $profile
        Status = $(if ($exited) { 'EXITED' } else { 'RUNNING' })
        ExitCode = $(if ($exited) { $process.ExitCode })
        ProcessId = $process.Id
        Logs = (Test-Path -LiteralPath (Join-Path $folder 'logs'))
    }
    if (-not $exited) { break }
}
ConvertTo-Json -InputObject @($results) | Set-Content -LiteralPath (Join-Path $profilesRoot 'runtime-results.json') -Encoding UTF8
$results | Format-Table -AutoSize
