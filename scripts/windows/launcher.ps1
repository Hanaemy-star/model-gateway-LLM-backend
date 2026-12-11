# Windows 10/11, PowerShell 5.1+, Docker Desktop with Linux containers (WSL2).
# Uses the existing application; adds no replacement backend or fake inference.
[CmdletBinding()]
param(
    [ValidateSet('start','demo','failover','stop','status')][string]$Action = 'start',
    [ValidateSet('cpu','gpu')][string]$Mode = 'cpu'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $Root
$LocalDir = Join-Path $Root '.local'
$SecretsFile = Join-Path $LocalDir 'demo-credentials.clixml'
$ModeFile = Join-Path $LocalDir 'windows-mode.txt'
$BaseUrl = 'http://127.0.0.1:8000'
$Compose = @('-f','compose.yaml')
$script:Mode = $Mode

function Say([string]$Message) { Write-Host ('[Gateway] ' + $Message) -ForegroundColor Cyan }
function Bad([string]$Message) { Write-Host ('[ERROR] ' + $Message) -ForegroundColor Red }
function EnsureOk([string]$Label) {
    if ($LASTEXITCODE -ne 0) { throw "${Label} failed (exit code $LASTEXITCODE)." }
}
function UseMode([string]$Requested, [bool]$Remember = $false) {
    if ($Remember) {
        New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
        Set-Content -Path $ModeFile -Value $Requested -Encoding ASCII
    } elseif (Test-Path $ModeFile) {
        $Requested = (Get-Content $ModeFile -Raw).Trim()
    }
    if ($Requested -notin @('cpu','gpu')) { $Requested = 'cpu' }
    $script:Mode = $Requested
    $script:Compose = @('-f','compose.yaml')
    if ($Requested -eq 'cpu') {
        $script:Compose += @('-f','compose.windows-cpu.yaml')
    } else {
        $script:Compose += @('-f','compose.gpu.yaml')
    }
    Say "Mode: $Requested"
}
function DockerReady {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw 'Docker command not found. Install Docker Desktop for Windows and reopen PowerShell.'
    }
    & docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { return }

    $Desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path $Desktop) {
        Say 'Trying to start Docker Desktop...'
        Start-Process -FilePath $Desktop | Out-Null
    }
    for ($i=0; $i -lt 45; $i++) {
        Start-Sleep -Seconds 2
        & docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return }
    }
    throw 'Docker daemon is not available. Start Docker Desktop and choose Linux containers / WSL 2 engine.'
}
function ComposeRun([string[]]$Arguments) {
    & docker compose @Compose @Arguments
    EnsureOk ('docker compose ' + ($Arguments -join ' '))
}
function EnsureGitignore {
    if (-not (Test-Path '.gitignore')) {
        Set-Content -Path '.gitignore' -Value '.env' -Encoding ASCII
    }
    $existing = Get-Content '.gitignore'
    if ($existing -notcontains '.local/') {
        Add-Content -Path '.gitignore' -Value "`n# Demo-local encrypted credentials and reports`n.local/" -Encoding ASCII
    }
}
function InitEnv {
    if (-not (Test-Path '.env')) {
        if (-not (Test-Path '.env.example')) { throw 'Missing .env.example in project root.' }
        Copy-Item '.env.example' '.env'
        # Secure locally generated Grafana password for first install.
        $bytes = New-Object byte[] 24
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $password = ([Convert]::ToBase64String($bytes)).TrimEnd('=').Replace('+','A').Replace('/','B')
        $envText = Get-Content '.env' -Raw
        $envText = [Regex]::Replace($envText, '(?m)^GRAFANA_ADMIN_PASSWORD=.*$', ('GRAFANA_ADMIN_PASSWORD=' + $password))
        [System.IO.File]::WriteAllText((Join-Path $Root '.env'), $envText, [Text.UTF8Encoding]::new($false))
        Say 'Created .env with a generated Grafana admin password. Keep it private.'
    }
    $envLines = Get-Content '.env'
    foreach ($line in $envLines) {
        if ($line -match '^GATEWAY_PORT=(\d+)') { $script:BaseUrl = "http://127.0.0.1:$($Matches[1])" }
    }
}
function WaitHttp([string]$Url,[int]$Attempts,[int]$DelaySeconds) {
    for ($i=0; $i -lt $Attempts; $i++) {
        try {
            $reply = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 5
            if ($reply.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds $DelaySeconds
    }
    return $false
}
function OllamaReady([string]$Service) {
    for ($i=0; $i -lt 60; $i++) {
        & docker compose @Compose exec -T -e 'OLLAMA_HOST=http://127.0.0.1:11434' $Service ollama list 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return }
        Start-Sleep -Seconds 2
    }
    throw "$Service is not available. Check: docker compose logs $Service"
}
function EnsureModel([string]$Service,[string]$Model) {
    $names = (& docker compose @Compose exec -T -e 'OLLAMA_HOST=http://127.0.0.1:11434' $Service ollama list) | Out-String
    EnsureOk "ollama list $Service"
    if ($names.Contains($Model)) {
        Say "Model already installed on ${Service}: $Model"
        return
    }
    Say "Downloading $Model to $Service (first setup needs internet)."
    & docker compose @Compose exec -T -e 'OLLAMA_HOST=http://127.0.0.1:11434' $Service ollama pull $Model
    EnsureOk "ollama pull $Model"
}
function SecureToPlain([Security.SecureString]$S) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($S)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
function ApiGet([string]$Path,[string]$Token) {
    return Invoke-RestMethod -Uri ($script:BaseUrl + $Path) -Method Get -Headers @{Authorization="Bearer $Token"} -TimeoutSec 25
}
function ApiPost([string]$Path,[string]$Token,[object]$Body,[string]$Method='Post') {
    $json = ConvertTo-Json -InputObject $Body -Depth 10 -Compress
    return Invoke-RestMethod -Uri ($script:BaseUrl + $Path) -Method $Method -ContentType 'application/json' -Headers @{Authorization="Bearer $Token"} -Body $json -TimeoutSec 150
}
function LoadSecrets {
    if (-not (Test-Path $SecretsFile)) { throw 'Demo credentials missing. Run START-WINDOWS.cmd first.' }
    $creds = Import-Clixml $SecretsFile
    if ($creds.Admin -isnot [Security.SecureString] -or $creds.Client -isnot [Security.SecureString]) {
        throw 'Demo credentials are invalid or cannot be decrypted by this Windows account. Delete .local/demo-credentials.clixml and start again.'
    }
    return @{
        Admin=(SecureToPlain $creds.Admin)
        Client=(SecureToPlain $creds.Client)
        ClientId=[int]$creds.ClientId
    }
}
function InitializeKeys {
    New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
    if (Test-Path $SecretsFile) {
        try {
            $old = LoadSecrets
            $null = ApiGet '/admin/backends/health' $old.Admin
            Say 'Reusing encrypted demo credentials.'
            return
        } catch {
            Say 'Stored credentials no longer authorize this Gateway; issuing new demo credentials.'
        }
    }
    $adminScript = Get-Content (Join-Path $PSScriptRoot 'bootstrap_admin.py') -Raw
    $adminKey = (($adminScript | & docker compose @Compose exec -T gateway python -) | Out-String).Trim()
    EnsureOk 'admin bootstrap'
    if (-not $adminKey.StartsWith('gw')) { throw 'Admin bootstrap did not return a valid API key.' }

    $client = ApiPost '/admin/keys' $adminKey @{name='windows-demo-client'}
    $clientId = [int]$client.id
    $clientKey = [string]$client.api_key
    $null = ApiPost "/admin/keys/$clientId/quota" $adminKey @{token_limit=100000} 'Put'
    $saved = @{
        Admin=(ConvertTo-SecureString $adminKey -AsPlainText -Force)
        Client=(ConvertTo-SecureString $clientKey -AsPlainText -Force)
        ClientId=$clientId
    }
    # Windows Export-Clixml encrypts SecureStrings with DPAPI for this Windows user.
    $saved | Export-Clixml -Path $SecretsFile -Force
    Say 'Created admin/client keys and quota. Keys encrypted for the current Windows user.'
}
function ShowStatus {
    ComposeRun @('ps')
    try {
        $health = Invoke-RestMethod -Uri ($script:BaseUrl + '/health') -TimeoutSec 10
        Say "Gateway health: $($health.status)"
    } catch { Say 'Gateway HTTP health: not reachable.' }
}
function GetCompletion([string]$Model,[string]$Question,[int]$MaxTokens=42) {
    $tokens = LoadSecrets
    $payload = @{model=$Model; messages=@(@{role='user';content=$Question}); temperature=0.7; max_tokens=$MaxTokens; stream=$false}
    return ApiPost '/v1/chat/completions' $tokens.Client $payload
}
function SafeContent([object]$Response) {
    try { return [string]$Response.choices[0].message.content }
    catch { return '[response format unknown]' }
}
function HtmlEsc([string]$Text) { return [System.Net.WebUtility]::HtmlEncode($Text) }
function RenderReport([object[]]$Results,[string]$Title) {
    New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
    $cards = foreach ($res in $Results) {
        $state = if ($res.Success) { 'ok' } else { 'bad' }
        $label = if ($res.Success) { 'PASS' } else { 'CHECK' }
        '<article class="card ' + $state + '"><div class="state">' + $label + '</div><h3>' + (HtmlEsc $res.Name) + '</h3><pre>' + (HtmlEsc $res.Details) + '</pre></article>'
    }
    $url = $script:BaseUrl
    $output = @"
<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LLM Gateway / Demo</title><style>
:root{color-scheme:dark}body{margin:0;background:#080e1a;color:#ecf0f8;font:16px/1.5 Segoe UI,Arial,sans-serif}
main{max-width:1080px;margin:auto;padding:36px 24px}h1{font-size:44px;letter-spacing:-.03em;margin:8px 0}h2{font-size:22px;margin-top:30px}
.badge{color:#69e8ad;letter-spacing:.18em;font-weight:700;font-size:12px}.lead{color:#aebbd2;max-width:780px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin-top:24px}
.card{background:#121c2c;border:1px solid #2b3d55;border-radius:14px;padding:20px;box-shadow:0 12px 25px #0004}
.card.ok{border-top:3px solid #2cce99}.card.bad{border-top:3px solid #f59e77}.state{font-size:12px;letter-spacing:.16em;color:#69e8ad;font-weight:700}
.card.bad .state{color:#ffd39e}h3{margin:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px;color:#dae4f6}
a{display:inline-block;color:#091422;background:#67e8bb;text-decoration:none;padding:10px 15px;border-radius:8px;margin:6px 6px 6px 0;font-weight:700}
.note{font-size:13px;color:#aab8cf;margin-top:32px}
</style></head><body><main><div class="badge">MIPT • SYSTEMS ENGINEERING</div>
<h1>LLM Gateway <span style="color:#67e8bb">/ Live evidence</span></h1>
<p class="lead">$Title. Этот отчёт содержит результаты запросов в работающий Docker Gateway, а не сгенерированные ответы-макеты.</p>
<div><a href="$url/docs">FastAPI / Swagger</a><a href="http://127.0.0.1:3000">Grafana</a><a href="http://127.0.0.1:9090">Prometheus</a><a href="https://github.com/Hanaemy-star/model-gateway-LLM-backend/actions">CI/CD</a></div>
<h2>Проверенные функции</h2><div class="grid">$($cards -join "`n")</div>
<p class="note">Secrets не сохранены в HTML. Model-level ACL и воспроизводимый ShareGPT/BurstGPT benchmark не входят в этот demo: они не реализованы в текущем проекте.</p>
</main></body></html>
"@
    $path = Join-Path $LocalDir 'demo-report.html'
    [System.IO.File]::WriteAllText($path,$output,[Text.UTF8Encoding]::new($false))
    Start-Process $path
    Say "Demo report: $path"
}
function RunDemo {
    $creds = LoadSecrets
    $results = New-Object 'System.Collections.Generic.List[object]'
    try {
        $h = Invoke-RestMethod -Uri ($script:BaseUrl + '/health') -TimeoutSec 10
        $results.Add(@{Name='FastAPI health';Success=($h.status -eq 'ok');Details=($h | ConvertTo-Json -Compress)})
    } catch { $results.Add(@{Name='FastAPI health';Success=$false;Details=$_.Exception.Message}) }
    try {
        $backends = ApiGet '/admin/backends/health' $creds.Admin
        $results.Add(@{Name='Health Checker';Success=[bool]$backends.backends.'ollama-a'.healthy;Details=($backends | ConvertTo-Json -Depth 5)})
    } catch { $results.Add(@{Name='Health Checker';Success=$false;Details=$_.Exception.Message}) }
    foreach ($name in @('qwen2.5:0.5b','qwen2.5:1.5b','qwen-auto','qwen-least-busy','qwen-by-length')) {
        Say "Testing logical model: $name"
        try {
            $resp = GetCompletion $name 'What is a GPU? Answer in one sentence.' 32
            $text = SafeContent $resp
            $results.Add(@{Name="Model / $name";Success=($text.Length -gt 0);Details=$text})
            Write-Host ("  " + $text.Substring(0,[Math]::Min(150,$text.Length)))
        } catch {
            Bad "$name request failed: $($_.Exception.Message)"
            $results.Add(@{Name="Model / $name";Success=$false;Details=$_.Exception.Message})
        }
    }
    try {
        $quota = ApiGet "/admin/keys/$($creds.ClientId)/quota" $creds.Admin
        $results.Add(@{Name='SQLite quota';Success=($quota.token_limit -gt 0);Details=($quota | ConvertTo-Json -Depth 5)})
    } catch { $results.Add(@{Name='SQLite quota';Success=$false;Details=$_.Exception.Message}) }
    try {
        $m = Invoke-WebRequest -UseBasicParsing -Uri ($script:BaseUrl + '/metrics') -TimeoutSec 10
        $sample = ($m.Content -split "`n" | Where-Object { $_ -match '^gateway_backend_(attempts|healthy)' } | Select-Object -First 10) -join "`n"
        $results.Add(@{Name='Prometheus metrics';Success=($m.StatusCode -eq 200 -and $m.Content.Contains('gateway_backend_'));Details=$sample})
    } catch { $results.Add(@{Name='Prometheus metrics';Success=$false;Details=$_.Exception.Message}) }
    RenderReport $results.ToArray() 'JSON completions, 5 routing aliases, health, quota, metrics'
    Say 'Streaming SSE test: opening a token stream in this terminal...'
    $payload = @{model='qwen2.5:0.5b';messages=@(@{role='user';content='Count from one to five.'});stream=$true;max_tokens=40;temperature=0.7}
    $json = ConvertTo-Json $payload -Depth 10 -Compress
    $json | & curl.exe -N -sS --max-time 120 ($script:BaseUrl + '/v1/chat/completions') -H ("Authorization: Bearer " + $creds.Client) -H 'Content-Type: application/json' --data-binary '@-'
    EnsureOk 'SSE request'
    Say 'Ready for presentation: report + Swagger + Grafana + Prometheus.'
}
function RunFailover {
    $creds = LoadSecrets
    Say 'Checking two healthy Ollama backends before failure injection...'
    $initial = ApiGet '/admin/backends/health' $creds.Admin
    if (-not ($initial.backends.'ollama-a'.healthy -and $initial.backends.'ollama-b'.healthy)) {
        throw 'Both ollama-a and ollama-b must be healthy before failover demo.'
    }
    Say 'Stopping only Ollama A. Ollama B and volumes will remain intact.'
    try {
        ComposeRun @('stop','ollama-a')
        $unhealthy = $false
        for ($i=0; $i -lt 25; $i++) {
            Start-Sleep -Seconds 2
            $st = ApiGet '/admin/backends/health' $creds.Admin
            if (-not $st.backends.'ollama-a'.healthy) { $unhealthy = $true; break }
        }
        if (-not $unhealthy) { throw 'Health checker has not marked Ollama A unhealthy.' }
        Say 'Ollama A is unhealthy. Sending qwen-auto request via remaining Ollama B...'
        $resp = GetCompletion 'qwen-auto' 'Say: failover worked' 32
        Write-Host ('Fallback response: ' + (SafeContent $resp)) -ForegroundColor Green
    } finally {
        Say 'Restarting Ollama A (always, even if a test failed).'
        ComposeRun @('start','ollama-a')
        Say 'Ollama A restarted. Backend health will recover after successful probes.'
    }
}

try {
    if ($Action -eq 'start') {
        if (-not (Test-Path 'compose.yaml')) { throw 'compose.yaml not found in current project.' }
        DockerReady
        UseMode $Mode $true
        EnsureGitignore
        InitEnv
        ComposeRun @('config','--quiet')
        Say 'Starting Redis + two Ollama servers...'
        ComposeRun @('up','-d','redis','ollama-a','ollama-b')
        OllamaReady 'ollama-a'
        OllamaReady 'ollama-b'
        EnsureModel 'ollama-a' 'qwen2.5:0.5b'
        EnsureModel 'ollama-b' 'qwen2.5:1.5b'
        Say 'Building and starting Gateway + monitoring...'
        ComposeRun @('up','-d','--build','gateway','prometheus','grafana')
        if (-not (WaitHttp ($script:BaseUrl + '/health') 50 2)) {
            throw 'Gateway health not ready. Inspect docker compose logs gateway.'
        }
        InitializeKeys
        ShowStatus
        Say 'Open DEMO-WINDOWS.cmd to demonstrate requests, routing, SSE, quota, and metrics.'
        Start-Process ($script:BaseUrl + '/docs')
    } else {
        DockerReady
        UseMode $Mode $false
        InitEnv
        switch ($Action) {
            'demo' { RunDemo }
            'failover' { RunFailover }
            'status' { ShowStatus }
            'stop' { ComposeRun @('down'); Say 'Stopped. Named volumes, SQLite and Ollama models were preserved.' }
        }
    }
} catch {
    Bad $_.Exception.Message
    Write-Host 'Hint: see docs/windows_one_click.md (commands and troubleshooting).' -ForegroundColor Yellow
    exit 1
}
