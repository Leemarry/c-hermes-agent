#Requires -Version 7.0
<#
.SYNOPSIS
    验证任意 OpenAI 兼容模型端点（/models + /chat/completions），不回显 API Key。

.DESCRIPTION
    配置通过参数或环境变量传入（推荐环境变量，避免密钥进入命令历史）：
      CP_TEST_LLM_BASE_URL   例如 https://ai.muxllm.com/v1
      CP_TEST_LLM_API_KEY    Bearer Key
      CP_TEST_LLM_MODEL_ID   待验证模型 ID
    退出码：0 全部通过；1 配置缺失；2 端点不可达/认证失败；3 模型不存在或对话失败。

.EXAMPLE
    $env:CP_TEST_LLM_BASE_URL='https://ai.muxllm.com/v1'
    $env:CP_TEST_LLM_API_KEY='<key>'
    $env:CP_TEST_LLM_MODEL_ID='deepseek-v4.1-flash-1214'
    pwsh -NoProfile -File scripts/test-model-connection.ps1
#>
param(
    [string]$BaseUrl = $env:CP_TEST_LLM_BASE_URL,
    [string]$ApiKey = $env:CP_TEST_LLM_API_KEY,
    [string]$ModelId = $env:CP_TEST_LLM_MODEL_ID,
    [string]$Prompt = '只回复：OK',
    [int]$TimeoutSec = 45,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'

function Format-BaseUrl([string]$raw) {
    $b = $raw.Trim().TrimEnd('/')
    if ($b -match '/chat/completions$') { return ($b -replace '/chat/completions$', '') }
    if ($b -match '/(api/)?v\d+(\.\d+)?$') { return $b }
    return "$b/v1"
}

function Write-Result([bool]$Ok, [string]$Stage, [string]$Message, [object]$Extra = $null) {
    $payload = [ordered]@{
        ok = $Ok
        stage = $Stage
        message = $Message
        base_url = if ($script:NormalizedBase) { $script:NormalizedBase } else { $BaseUrl }
        model_id = $ModelId
    }
    if ($Extra) { foreach ($k in $Extra.Keys) { $payload[$k] = $Extra[$k] } }
    if ($Json) {
        [pscustomobject]$payload | ConvertTo-Json -Depth 5
    } else {
        Write-Host ("[{0}] {1}: {2}" -f $(if ($Ok) { 'OK' } else { 'FAIL' }), $Stage, $Message)
        foreach ($k in @('model_supported', 'available_models', 'reply', 'http_status')) {
            if ($payload.Contains($k)) { Write-Host ("  {0}: {1}" -f $k, $payload[$k]) }
        }
    }
}

if (-not $BaseUrl -or -not $ApiKey -or -not $ModelId) {
    Write-Result $false 'config' '缺少 BaseUrl / ApiKey / ModelId（可用 CP_TEST_LLM_BASE_URL / CP_TEST_LLM_API_KEY / CP_TEST_LLM_MODEL_ID 环境变量传入）'
    exit 1
}

$script:NormalizedBase = Format-BaseUrl $BaseUrl
$headers = @{ Authorization = "Bearer $ApiKey"; 'Content-Type' = 'application/json' }

try {
    $modelsResp = Invoke-WebRequest -Uri "$($script:NormalizedBase)/models" -Headers $headers -TimeoutSec $TimeoutSec -SkipHttpErrorCheck
} catch {
    Write-Result $false 'models' ("端点连接失败：" + $_.Exception.Message)
    exit 2
}
if ($modelsResp.StatusCode -lt 200 -or $modelsResp.StatusCode -ge 300) {
    Write-Result $false 'models' ("/models 返回 HTTP " + $modelsResp.StatusCode) @{ http_status = $modelsResp.StatusCode }
    exit 2
}

$available = @()
try {
    $modelsData = $modelsResp.Content | ConvertFrom-Json
    $available = @($modelsData.data | ForEach-Object { $_.id } | Where-Object { $_ })
} catch {}
$supported = $available -contains $ModelId

$body = @{
    model = $ModelId
    messages = @(@{ role = 'user'; content = $Prompt })
    max_tokens = 16
} | ConvertTo-Json -Depth 5
try {
    $chatResp = Invoke-WebRequest -Uri "$($script:NormalizedBase)/chat/completions" -Method Post -Headers $headers -Body $body -TimeoutSec $TimeoutSec -SkipHttpErrorCheck
} catch {
    Write-Result $false 'chat' ("对话请求失败：" + $_.Exception.Message) @{ model_supported = $supported; available_models = $available }
    exit 2
}

if ($chatResp.StatusCode -lt 200 -or $chatResp.StatusCode -ge 300) {
    $detail = ''
    try {
        $err = $chatResp.Content | ConvertFrom-Json
        $detail = [string]($err.error.message)
    } catch { $detail = ($chatResp.Content | Select-Object -First 1) }
    if ($detail.Length -gt 180) { $detail = $detail.Substring(0, 180) + '…' }
    Write-Result $false 'chat' ("HTTP $($chatResp.StatusCode)：$detail") @{ model_supported = $supported; available_models = $available; http_status = $chatResp.StatusCode }
    if (-not $supported) { exit 3 } else { exit 2 }
}

try {
    $chatData = $chatResp.Content | ConvertFrom-Json
    $reply = [string]$chatData.choices[0].message.content
} catch {
    Write-Result $false 'chat' '响应不是合法 OpenAI chat.completion JSON' @{ model_supported = $supported; available_models = $available }
    exit 3
}
Write-Result $true 'chat' '模型连通且可完成对话' @{ model_supported = $supported; available_models = $available; reply = $reply; http_status = $chatResp.StatusCode }
exit 0
