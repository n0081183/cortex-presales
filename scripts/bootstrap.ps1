# bootstrap.ps1 — Windows PowerShell bootstrap.
# Same job as bootstrap.sh: sync workspace, run doctor.
# Usage:
#   .\scripts\bootstrap.ps1
#   .\scripts\bootstrap.ps1 --fix

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot  = Resolve-Path (Join-Path $ScriptDir "..")
Set-Location $RepoRoot

# ─── uv ────────────────────────────────────────────────────────────
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv not found. Install: https://docs.astral.sh/uv/getting-started/installation/"
    exit 1
}

Write-Host "==> bootstrap: syncing workspace"
uv sync --all-extras

# Verify install; fallback to explicit editable installs if uv missed them.
$testImport = uv run python -c "import fastapi" 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "==> bootstrap: detected incomplete install — reinstalling workspace packages"
    uv pip install `
        -e packages/ir `
        -e packages/observability `
        -e packages/audit `
        -e packages/corpus `
        -e packages/pipeline `
        -e packages/intake `
        -e packages/indexstore `
        -e packages/generate `
        -e packages/sync `
        -e "packages/web/backend" `
        -e packages/doctor `
        -e apps/api `
        -e apps/cli
}

Write-Host "==> bootstrap: seeding config"
if (-not (Test-Path "config\runtime.toml"))  { Copy-Item "config\runtime.example.toml"  "config\runtime.toml" }
if (-not (Test-Path "config\secrets.env"))   { Copy-Item "config\secrets.env.example"   "config\secrets.env" }

Write-Host "==> bootstrap: doctor"
$DoctorSrc = Join-Path $RepoRoot "packages\doctor\src"
if (Test-Path $DoctorSrc) {
    $env:PYTHONPATH = "$DoctorSrc;$env:PYTHONPATH"
    uv run python -m cortex_doctor --fix @args
} else {
    uv run python scripts/doctor.py @args
}

Write-Host ""
Write-Host "==> bootstrap: done."
Write-Host ""
Write-Host "  Next steps:"
Write-Host '    $env:CORTEX_WEB_TOKEN = [System.Web.Security.Membership]::GeneratePassword(32, 4)'
Write-Host '    $env:CORTEX_WEB_ADMINS = ''["shared"]'''
Write-Host "    make serve   # http://127.0.0.1:8080"
