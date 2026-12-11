
#requires -Version 5.1
[CmdletBinding()]
param([switch]$Push)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $Root

function Say([string]$Text) { Write-Host ('[Release] '+$Text) -ForegroundColor Cyan }
function CheckExit([string]$Label) {
    if ($LASTEXITCODE -ne 0) { throw ('{0} failed, exit code {1}' -f $Label, $LASTEXITCODE) }
}
function GitArgs([string[]]$Arguments) {
    & git @Arguments
    CheckExit ('git ' + ($Arguments -join ' '))
}
function IsDatabaseOrSecret([string]$Name) {
    $name = $Name.Replace('\','/')
    $leaf = [System.IO.Path]::GetFileName($name).ToLowerInvariant()
    if ($name -match '(^|/)(data|\.local)/') { return $true }
    if ($leaf -eq '.env' -or ($leaf -like '.env.*' -and $leaf -ne '.env.example' -and $leaf -ne '.env.template')) { return $true }
    if ($leaf -match '\.(sqlite|sqlite3|db|db3)(-(shm|wal|journal))?$') { return $true }
    if ($leaf -match '\.(key|pem|p12|pfx)$') { return $true }
    return $false
}
function IsJunk([string]$Name) {
    $leaf=[System.IO.Path]::GetFileName($Name)
    return ($leaf -like 'PACKET_09_*' -or $leaf -like '*.bak')
}

Say 'Checking Git clone and branch...'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git not installed. Run: winget install -e --id Git.Git' }
& git rev-parse --is-inside-work-tree 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'This directory is NOT a git clone. Clone the GitHub repository first, then extract ZIP into that clone.' }
$currentBranch=(& git branch --show-current).Trim()
if ($currentBranch -ne 'main') { throw ('Expected main branch, found ' + $currentBranch + '. Switch to main in a fresh clone.') }
$remote = (& git remote get-url origin).Trim()
if ($remote -notmatch 'Hanaemy-star/model-gateway-LLM-backend(\.git)?$') {
    throw ('Wrong GitHub remote: '+$remote)
}
Say ('Repository: ' + $remote)

Say 'Removing packaging leftovers from Git and untracking local databases without deleting their local copies...'
$tracked = @(& git ls-files)
foreach ($path in $tracked) {
    if (IsDatabaseOrSecret $path) {
        & git rm --cached -- $path | Out-Null
        CheckExit ('untrack sensitive file: ' + $path)
        Say ('UNTRACKED, kept locally: ' + $path)
    } elseif (IsJunk $path) {
        & git rm -- $path | Out-Null
        CheckExit ('remove packaging leftover: ' + $path)
        Say ('REMOVED from repository: ' + $path)
    }
}

# Stage only the exact, known patch files, not unrelated untracked files in the user's clone.
$allowed = Get-Content (Join-Path $PSScriptRoot 'manifest.txt') -Encoding UTF8
foreach ($path in $allowed) {
    if ([string]::IsNullOrWhiteSpace($path)) { continue }
    if (-not (Test-Path (Join-Path $Root $path))) { throw ('Patch file missing: ' + $path) }
    & git add -- $path
    CheckExit ('stage ' + $path)
}

$staged = @(& git diff --cached --name-only --diff-filter=ACMR)  # Exclude deletions: removing DB files is the goal.
$badStaged = @($staged | Where-Object { IsDatabaseOrSecret $_ })
if ($badStaged.Count -gt 0) { throw ('Sensitive files were staged unexpectedly: '+($badStaged -join ', ')) }

Say 'Running hygiene checker and Python syntax validation...'
if (Get-Command python -ErrorAction SilentlyContinue) {
    & python scripts/check_submission_hygiene.py
    CheckExit 'Git hygiene'
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker not found. Start Docker Desktop.' }
& docker info --format '{{.OSType}}' | Out-Null
CheckExit 'Docker Engine'
& docker compose config --quiet
CheckExit 'Default CPU-compatible Compose config'

# The test suite needs Redis and mock LLM health endpoints. Run isolated ephemeral Redis
# and a Python 3.12 uv QA container; this will NOT use or remove the user's existing
# model-gateway-stack volumes or running Gateway services.
$redisName = 'gateway-teacher-qa-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
try {
    Say 'Starting ISOLATED Redis for quality checks (no project volumes are touched)...'
    & docker run -d --name $redisName redis:7-alpine | Out-Null
    CheckExit 'start isolated QA Redis'
    $ready = $false
    for ($i=0; $i -lt 25; $i++) {
        $answer = (& docker exec $redisName redis-cli ping 2>$null | Out-String).Trim()
        if ($answer -eq 'PONG') { $ready=$true;break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Isolated Redis did not become ready.' }

    Say 'Running full Ruff + mypy across gateway + pytest/coverage in Python 3.12 Docker container...'
    $qa = 'set -e; command -v git >/dev/null || (apt-get update -qq && apt-get install -y -qq git); git config --global --add safe.directory /work; uv sync --locked --dev; uv run --no-sync python scripts/mock_llm_health.py --ports 11434 11435 & MOCK_PID=$!; trap "kill $MOCK_PID 2>/dev/null || true" EXIT; sleep 2; bash scripts/qa.sh'
    & docker run --rm --network "container:$redisName" --mount "type=bind,source=$Root,target=/work" -w /work ghcr.io/astral-sh/uv:python3.12-bookworm bash -lc $qa
    CheckExit 'full QA (including complete package mypy)'
} finally {
    & docker rm -f $redisName 2>$null | Out-Null
}
Say 'Full local QA PASSED.'

if ($Push) {
    $diff = (& git diff --cached --name-only | Out-String).Trim()
    if (-not $diff) { Say 'Nothing to commit.' }
    else {
        GitArgs @('commit','-m','fix: full-package typing, portable CPU Docker, secure repository hygiene')
    }
    Say 'Pushing main to GitHub...'
    GitArgs @('push','origin','main')
    Say 'Push completed. Open GitHub Actions to verify tests-and-quality and docker-publish.'
} else {
    Say 'Validated; run with -Push to commit and push.'
}
Say 'Important: previously committed databases remain in Git HISTORY. Revoke exposed keys and consider history cleanup separately.'
