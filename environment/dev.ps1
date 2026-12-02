param([Parameter(ValueFromRemainingArguments=$true)][string[]]$UvArgs)
$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'

# Prefer project .venv, then UV_PYTHON if already set, else let uv resolve from PATH/.python-version.
if (Test-Path -LiteralPath $projectPython) {
    $env:UV_PYTHON = $projectPython
} elseif (-not $env:UV_PYTHON) {
    Remove-Item Env:UV_PYTHON -ErrorAction SilentlyContinue
}
$env:UV_PYTHON_DOWNLOADS = if ($env:UV_PYTHON_DOWNLOADS) { $env:UV_PYTHON_DOWNLOADS } else { 'never' }

# Optional local cache / tool bin overrides (no machine-specific defaults required).
if (-not $env:UV_CACHE_DIR -and (Test-Path -LiteralPath (Join-Path (Split-Path $RepoRoot) 'AgentForge-Tools\uv-cache'))) {
    $env:UV_CACHE_DIR = Join-Path (Split-Path $RepoRoot) 'AgentForge-Tools\uv-cache'
}
$toolsBin = Join-Path (Split-Path $RepoRoot) 'AgentForge-Tools\bin'
if (Test-Path -LiteralPath $toolsBin) {
    $env:Path = $toolsBin + ';' + $env:Path
}

$uvExe = $null
if ($env:AGENTFORGE_UV) { $uvExe = $env:AGENTFORGE_UV }
if (-not $uvExe) {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { $uvExe = $cmd.Source }
}
if (-not $uvExe -or -not (Test-Path -LiteralPath $uvExe)) {
    throw "uv not found on PATH. Install uv or set AGENTFORGE_UV to the uv executable."
}

Push-Location $RepoRoot
try {
    & $uvExe @UvArgs
    if ($LASTEXITCODE -ne 0) { throw "uv exited with code $LASTEXITCODE" }
} finally { Pop-Location }
