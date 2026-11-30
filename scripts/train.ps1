param(
    [ValidateSet('sft', 'grpo')][string]$Mode = 'sft',
    [string]$ProjectRoot = $(if ($env:MAKE3D_HOME) { $env:MAKE3D_HOME } else { Split-Path $PSScriptRoot -Parent }),
    [string]$Model,
    [string]$Dataset,
    [string]$Output,
    [int]$MaxSteps = 0,
    [string]$ResumeFromCheckpoint,
    [switch]$DryRun,
    [switch]$IncludePlan
)

$ErrorActionPreference = 'Stop'
$rootPath = [IO.Path]::GetFullPath($ProjectRoot)
$python = Join-Path $rootPath '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) {
    throw "Project Python environment is missing at $python"
}
$release = Split-Path $PSScriptRoot -Parent
$env:PYTHONPATH = Join-Path $release 'src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PIP_CACHE_DIR = Join-Path $rootPath 'cache/pip'
$env:TEMP = Join-Path $rootPath 'tmp'
$env:TMP = $env:TEMP
$arguments = @('-m', 'make3d.train', '--project-root', $rootPath, '--mode', $Mode)
if ($Model) { $arguments += @('--model', $Model) }
if ($Dataset) { $arguments += @('--dataset', $Dataset) }
if ($Output) { $arguments += @('--output', $Output) }
if ($MaxSteps -gt 0) { $arguments += @('--max-steps', $MaxSteps) }
if ($ResumeFromCheckpoint) { $arguments += @('--resume-from-checkpoint', $ResumeFromCheckpoint) }
if ($DryRun) { $arguments += '--dry-run' }
if ($IncludePlan) { $arguments += '--include-plan' }
& $python @arguments
exit $LASTEXITCODE
