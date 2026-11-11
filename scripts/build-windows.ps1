[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$BuildPython,
    [Parameter(Mandatory=$true)][string]$OutputRoot
)
$ErrorActionPreference = 'Stop'
# Use an explicitly prepared external venv; never resolve Python from PATH.
& $BuildPython -I -B -X utf8 (Join-Path $PSScriptRoot '..\packaging\windows\build_poc.py') --output-root $OutputRoot
exit $LASTEXITCODE
