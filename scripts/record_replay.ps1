param(
    [Parameter(Mandatory=$true)][string]$RecordingDir,
    [string]$Scene = 'SF6 Analysis',
    [ValidateRange(1,43200)][int]$Seconds = 60,
    [ValidateRange(1,65535)][int]$Port = 4455
)
$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path -Parent $PSScriptRoot
$PythonPath = Join-Path $ProjectDir '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $PythonPath)) { throw 'Create the project environment with uv sync --locked first.' }
$ResolvedRecordingDir = (Resolve-Path -LiteralPath $RecordingDir).Path
$SessionName = (Get-Date -Format 'yyyyMMdd_HHmmss') + '_' + [guid]::NewGuid().ToString('N').Substring(0,8)
$SessionDir = Join-Path $ProjectDir ('analysis/obs_sessions/' + $SessionName)
Push-Location -LiteralPath $ProjectDir
try {
    & $PythonPath -m sf6_analysis capture record --scene $Scene --recording-dir $ResolvedRecordingDir --seconds $Seconds --port $Port --output $SessionDir
    $ResultCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $ResultCode
