<#
.SYNOPSIS
  MedLink developer helper for Windows + Docker Desktop (P8.4). Linux/WSL twin: scripts/dev.sh.

.EXAMPLE
  .\scripts\dev.ps1 up          # build and start the whole stack (detached)
  .\scripts\dev.ps1 down        # stop the stack (volumes kept)
  .\scripts\dev.ps1 migrate     # alembic upgrade head (in the api image)
  .\scripts\dev.ps1 seed        # python -m seeds (in the api image; idempotent)
  .\scripts\dev.ps1 test        # backend + ml test suites with the local Python
  .\scripts\dev.ps1 build-kb    # python ml/src/build_kb.py (local Python)
  .\scripts\dev.ps1 train       # prepare_data -> train_classifiers -> build_symptom_index -> eval_classifier (local Python)
  .\scripts\dev.ps1 logs api    # follow logs
  .\scripts\dev.ps1 ps          # service status
  .\scripts\dev.ps1 validate    # static checks of deploy/ (no Docker needed)

  $env:PYTHON selects the interpreter (default: python). Activate the project venv first.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('up', 'down', 'migrate', 'seed', 'test', 'build-kb', 'train', 'logs', 'ps', 'validate', 'help')]
    [string]$Command = 'help',

    [Parameter(Position = 1, ValueFromRemainingArguments = $true)]
    [string[]]$Rest = @()
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$ComposeFile = Join-Path $Root 'deploy\docker-compose.yml'
$EnvFile = Join-Path $Root '.env'
$Py = if ($env:PYTHON) { $env:PYTHON } else { 'python' }

function Fail([string]$Message) {
    Write-Error "dev.ps1: $Message"
    exit 1
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

function Invoke-Compose([string[]]$Arguments) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Fail 'docker not found - install/start Docker Desktop (see docs/DEPLOYMENT.md)'
    }
    if (-not (Test-Path $EnvFile)) {
        Fail "missing $EnvFile - copy .env.example to .env and fill it in"
    }
    Invoke-Checked 'docker' (@('compose', '--env-file', $EnvFile, '-f', $ComposeFile) + $Arguments)
}

function Test-Artifacts {
    $missing = @()
    foreach ($p in @('ml\artifacts\symptoms.json', 'ml\artifacts\diseases.json', 'ml\artifacts\xgb_model.json', 'ml\artifacts\symptom_embeddings.npy', 'ml\artifacts\alias_embeddings.npy', 'ml\artifacts\alias_index.json', 'ml\artifacts\chroma', 'ml\data\tables')) {
        if (-not (Test-Path (Join-Path $Root $p))) { $missing += $p }
    }
    if ($missing.Count -gt 0) {
        Fail ("missing: " + ($missing -join ', ') + " - run '.\scripts\dev.ps1 train' and '.\scripts\dev.ps1 build-kb' first (artefacts are mounted, not built into the image)")
    }
}

Push-Location $Root
try {
    switch ($Command) {
        'up' {
            Test-Artifacts
            Invoke-Compose (@('up', '--build', '-d') + $Rest)
            Write-Host 'web http://localhost:3000  api http://localhost:8000/docs  prometheus http://localhost:9090  grafana http://localhost:3001'
        }
        'down'    { Invoke-Compose (@('down') + $Rest) }
        'migrate' { Invoke-Compose @('run', '--rm', 'migrate-seed', 'alembic', 'upgrade', 'head') }
        'seed'    { Invoke-Compose @('run', '--rm', 'migrate-seed', 'python', '-m', 'seeds') }
        'test' {
            Push-Location (Join-Path $Root 'backend')
            try { Invoke-Checked $Py (@('-m', 'pytest') + $Rest) } finally { Pop-Location }
            Invoke-Checked $Py (@('-m', 'pytest', 'ml/tests') + $Rest)
        }
        'build-kb' { Invoke-Checked $Py (@('ml/src/build_kb.py') + $Rest) }
        'train' {
            Invoke-Checked $Py @('ml/src/prepare_data.py')
            Invoke-Checked $Py @('ml/src/train_classifiers.py')
            Invoke-Checked $Py @('ml/src/build_symptom_index.py')
            Invoke-Checked $Py @('ml/eval/eval_classifier.py')
        }
        'logs'     { Invoke-Compose (@('logs', '-f') + $Rest) }
        'ps'       { Invoke-Compose (@('ps') + $Rest) }
        'validate' { Invoke-Checked $Py (@('scripts/validate_deploy.py') + $Rest) }
        default    { Get-Help $PSCommandPath -Detailed }
    }
}
finally {
    Pop-Location
}
